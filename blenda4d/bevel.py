# SPDX-License-Identifier: GPL-3.0-or-later
"""The Bevel deformer: Blender's own Bevel modifier, shown the Blenda way.

What is in the file is only ever normal Bevel modifiers on the objects: switch to Blender, or open the file in plain
Blender, and that is all there is. While Blenda mode is on, they show as Bevel rows in the Object Manager, stand-ins
(small Empties marked b4d_type "bevel") whose Attribute Manager page edits the modifier's own settings. The
stand-ins are made when Blenda mode comes on (and after a file is opened or saved) and removed when it goes off and
before a file is saved, so they never reach the file.

A Bevel row reaches what any deformer reaches (deformers.targets): the object it sits under and everything under
that object; under a group (a Null), everything in the group. Each object it reaches gets a Bevel modifier with the
row's name and the same settings. The object it sits under keeps a list of its Bevel rows (b4d_bevel_rows) so the
rows come back as they were; a Bevel modifier no row claims gets a row of its own under its object.

Working with the row works on the modifiers:
- Create > Bevel with an object or a group selected puts it under that (Blender's own Bevel defaults).
- Dragging it elsewhere moves the modifiers, settings and all; under nothing, the modifiers go and the settings wait
  on the row until it is put under something again.
- Renaming it renames the modifiers. Its check mark switches them on and off in the views and in renders.
- Deleting it removes them."""
import json

import bpy

from . import kinds

KIND = "bevel"
MOD = "b4d_bevel_mod"           # row: the name its modifiers have
SAVED = "b4d_bevel_saved"       # row under nothing: its modifiers' settings, waiting
UID = "b4d_bevel_uid"           # row: its own id (a name can change; a copy gets a new id)
ROWS = "b4d_bevel_rows"         # the object a row sits under: the names of its Bevel rows
_SKIP = {"rna_type", "name", "type", "custom_profile", "is_override_data", "persistent_uid", "show_expanded",
         "show_on_cage", "show_in_editmode", "use_apply_on_spline", "is_active", "use_pin_to_last",
         "show_viewport", "show_render"}

_known = {}                     # row id -> {"parent", "mod", "obj", "targets"} at the last look
_busy = [False]


def is_bevel(ob):
    return ob is not None and ob.get("b4d_type") == KIND


def targets(row):
    from . import deformers
    return deformers.targets(row)


def _bevel(ob, name):
    m = ob.modifiers.get(name) if ob is not None and name else None
    return m if m is not None and m.type == "BEVEL" else None


def modifier(row):
    """The modifier the row's page shows (on the first object it reaches), or None."""
    name = row.get(MOD, "") if row is not None else ""
    return next((m for m in (_bevel(t, name) for t in targets(row)) if m is not None), None) if row else None


def _settings(m):
    out = {}
    for p in m.bl_rna.properties:
        if p.is_readonly or p.identifier in _SKIP or p.type in {"POINTER", "COLLECTION"}:
            continue
        v = getattr(m, p.identifier)
        out[p.identifier] = list(v) if hasattr(v, "__len__") and not isinstance(v, str) else v
    return out


def _apply(m, data):
    for k, v in (data or {}).items():
        try:
            if getattr(m, k) != v:
                setattr(m, k, v)
        except (AttributeError, TypeError, ValueError):
            pass


def _uid():
    import random
    return "%012x" % random.getrandbits(48)


def _rows_of(ob):
    return [str(n) for n in ob.get(ROWS, [])] if ob is not None else []


def _note(ob, name, add=True):
    """Add or take a row name on the object the row sits under."""
    if ob is None:
        return
    names = _rows_of(ob)
    if add and name not in names:
        ob[ROWS] = names + [name]
    elif not add and name in names:
        names.remove(name)
        if names:
            ob[ROWS] = names
        else:
            del ob[ROWS]


def _new_row(parent, name, obj_name=None):
    ob = bpy.data.objects.new(obj_name or name, None)
    ob["b4d_type"] = KIND
    ob[UID] = _uid()
    ob[MOD] = name
    ob.empty_display_type = "PLAIN_AXES"
    ob.empty_display_size = 0.0                        # nothing of its own to see: the bevel shows on the objects
    ob.hide_render = True
    coll = parent.users_collection[0] if parent is not None and parent.users_collection else bpy.context.scene.collection
    coll.objects.link(ob)
    if parent is not None:
        ob.parent = parent
    return ob


def _free_name(objs, base="Bevel"):
    taken = {m.name for o in objs for m in o.modifiers}
    if base not in taken:
        return base
    i = 1
    while "%s.%03d" % (base, i) in taken:
        i += 1
    return "%s.%03d" % (base, i)


# --- keeping rows and modifiers in step ------------------------------------------------------------------------------
def _process(scene, rows, claimed, new_known):
    for row in rows:
        uid = row[UID]
        k = _known.get(uid)
        name = str(row.get(MOD) or row.name)
        old_targets = [scene.objects.get(n) for n in (k["targets"] if k else [])]
        old_targets = [o for o in old_targets if o is not None]
        if k and row.name != k["obj"] and row.name != name:      # renamed in the Object Manager: so are its modifiers
            new = row.name
            for t in set(old_targets) | set(targets(row)):      # (an object it reaches may have been renamed too)
                m = _bevel(t, name)
                if m is not None:
                    m.name = new
            _note(row.parent, name, False)
            name = new
        tg = targets(row)
        lead = next((m for m in (_bevel(t, name) for t in tg + old_targets) if m is not None), None)
        if tg and (tg[0].name, name) in claimed:       # a copy of another row: modifiers of its own
            name = _free_name(tg, row.name if row.name != name else name)
            data = _settings(lead) if lead is not None else None
            lead = None
        else:
            data = _settings(lead) if lead is not None else json.loads(row.get(SAVED) or "null")
        on = bool(row.get("_b4d_enabled", True))
        for t in tg:
            m = _bevel(t, name)
            if m is None:
                m = t.modifiers.new(name, "BEVEL")
                m.show_expanded = False
                if m.name != name:                     # the name was taken by another kind of modifier
                    name = m.name
            if m is not lead and data:
                _apply(m, data)
            vis = on and not _carried(t, m)            # on a filleted shape the fillet carries the bevel
            if m.show_viewport != vis:
                m.show_viewport = vis
            if m.show_render != vis:
                m.show_render = vis
            claimed.add((t.name, name))
        gone = [t for t in old_targets if t not in tg]
        if not tg and lead is not None:                # under nothing: the settings wait on the row
            row[SAVED] = json.dumps(data)
        elif tg and SAVED in row:
            del row[SAVED]
        for t in gone:
            m = _bevel(t, name)
            if m is not None and (t.name, name) not in claimed:
                t.modifiers.remove(m)
        if k and k["parent"] and k["parent"] != (row.parent.name if row.parent else ""):
            _note(scene.objects.get(k["parent"]), k["mod"], False)
        if row.parent is not None:
            _note(row.parent, name)
        if row.get(MOD) != name:
            row[MOD] = name
        new_known[uid] = {"parent": row.parent.name if row.parent else "", "mod": name, "obj": row.name,
                          "targets": [t.name for t in tg], "on": on}


def sync(scene):
    if not hasattr(scene, "objects"):
        return
    rows = [ob for ob in scene.objects if is_bevel(ob)]
    ids = set()
    for ob in rows:                                    # every row has an id of its own (a copy gets a new one)
        if not ob.get(UID) or ob[UID] in ids:
            ob[UID] = _uid()
        ids.add(ob[UID])
    # a row deleted since the last look: its modifiers go too
    for uid, k in list(_known.items()):
        if uid in ids:
            continue
        for n in k["targets"]:
            m = _bevel(scene.objects.get(n), k["mod"])
            if m is not None:
                m.id_data.modifiers.remove(m)
        _note(scene.objects.get(k["parent"]), k["mod"], False)
    claimed, new_known = set(), {}
    _process(scene, rows, claimed, new_known)
    # rows that should be there and are not (Blenda back on, a file opened or saved): from the lists on objects
    made = []
    have = {(r.parent.name if r.parent else "", r.get(MOD)) for r in rows}
    for p in list(scene.objects):
        for name in _rows_of(p):
            if (p.name, name) in have:
                continue
            probe = _new_row(p, name)
            if any(_bevel(t, name) is not None and (t.name, name) not in claimed for t in targets(probe)):
                made.append(probe)
            else:                                      # its modifiers were removed in Blender mode: the row goes too
                bpy.data.objects.remove(probe)
                _note(p, name, False)
    _process(scene, made, claimed, new_known)
    # a Bevel modifier no row claims (added in Blender mode, or on a copied object): a row of its own
    made = []
    for host in list(scene.objects):
        if host.type != "MESH":
            continue
        for m in host.modifiers:
            if m.type == "BEVEL" and (host.name, m.name) not in claimed:
                made.append(_new_row(host, m.name))
                claimed.add((host.name, m.name))
    for r in made:
        claimed.discard((r.parent.name, r[MOD]))
    _process(scene, made, claimed, new_known)
    _known.clear()
    _known.update(new_known)
    _fillets(scene, new_known)


# --- a Bevel on a filleted shape: one rounding, the fillet plus the bevel ------------------------------------------
_FILLET_FLAGS = {"cube": ("Fillet",), "cylinder": ("Fillet",), "tube": ("Fillet",), "cone": ("Top Fillet", "Bottom Fillet")}


def _shape_mod(ob):
    """(kind, its generator modifier) of a procedural shape that has a fillet, else (None, None)."""
    from . import primitives
    kind = primitives.TYPE_TO_KIND.get(ob.get("b4d_type"))
    if kind not in _FILLET_FLAGS:
        return None, None
    m = next((m for m in ob.modifiers if m.type == "NODES" and m.node_group is not None
              and m.node_group.name.startswith("Blenda ")
              and primitives.EXTRA_FILLET in m.node_group.interface.items_tree), None)
    return (kind, m) if m is not None else (None, None)


def _fillet_on(ob):
    kind, gm = _shape_mod(ob)
    return gm is not None and any(bool(_get(gm, f)) for f in _FILLET_FLAGS[kind])


def _carried(ob, m):
    """Does the shape's fillet carry this Bevel (edges, measured in length, on a shape whose fillet is on)?"""
    return m.affect == "EDGES" and m.offset_type != "PERCENT" and _fillet_on(ob)


def _get(m, name):
    from . import primitives
    try:
        owner, attr = primitives.input_slot(m, name)
        return owner.path_resolve(attr) if attr.startswith("[") else getattr(owner, attr)
    except (KeyError, ValueError):
        return None


def _fillets(scene, rows):
    """A Bevel on a shape whose fillet is on adds its Amount to the fillet (the hidden Extra Fillet input), so the two
    make one rounding: a bevel alone finds no sharp edge on a filleted shape. Everything else: Extra Fillet back to 0."""
    from . import primitives
    extra = {}
    for k in rows.values():
        for n in k["targets"]:
            t = scene.objects.get(n)
            m = _bevel(t, k["mod"])
            if m is None or not k.get("on", True) or not _carried(t, m):
                continue
            extra[n] = extra.get(n, 0.0) + m.width / 0.01          # metres -> the shape's centimetres
    for ob in scene.objects:
        if ob.type != "MESH":
            continue
        kind, gm = _shape_mod(ob)
        if gm is None:
            continue
        want = round(extra.get(ob.name, 0.0), 4) if _fillet_on(ob) else 0.0
        have = _get(gm, primitives.EXTRA_FILLET)
        if have is not None and abs(have - want) > 1e-4:
            primitives.set_input(gm, gm.node_group.interface.items_tree[primitives.EXTRA_FILLET].identifier, want)
            ob.update_tag()                            # Blender 5.2 does not redraw the shape for an input set here


def remove_rows(scene=None):
    """The rows go (Blenda off, a file about to be saved); the modifiers and the lists on objects stay."""
    for sc in ([scene] if scene is not None else bpy.data.scenes):
        if not hasattr(sc, "objects"):
            continue
        for ob in [o for o in sc.objects if is_bevel(o)]:
            bpy.data.objects.remove(ob)
    _known.clear()


def _guarded(fn):
    def run(*args):
        if _busy[0]:
            return
        _busy[0] = True
        try:
            fn(*args)
        except Exception:
            import traceback
            traceback.print_exc()
        finally:
            _busy[0] = False
    return run


@bpy.app.handlers.persistent
def _on_update(scene, depsgraph=None):
    _guarded(sync)(scene)


_saving = {}                     # before a save: which rows were active and selected


@bpy.app.handlers.persistent
def _before_save(*_args):
    ctx = bpy.context
    act = ctx.view_layer.objects.active if ctx.view_layer is not None else None
    key = (lambda o: (o.parent.name if o.parent else "", o.get(MOD)))
    _saving.clear()
    _saving["active"] = key(act) if is_bevel(act) else None
    _saving["selected"] = [key(o) for o in ctx.scene.objects if is_bevel(o) and o.select_get()]
    _guarded(sync)(ctx.scene)
    _guarded(remove_rows)()


@bpy.app.handlers.persistent
def _after_save(*_args):
    scene = bpy.context.scene
    _guarded(sync)(scene)
    by = {(o.parent.name if o.parent else "", o.get(MOD)): o for o in scene.objects if is_bevel(o)}
    for key in _saving.get("selected", []):
        if key in by:
            by[key].select_set(True)
    if _saving.get("active") in by:
        bpy.context.view_layer.objects.active = by[_saving["active"]]
    _saving.clear()


@bpy.app.handlers.persistent
def _after_load(*_args):
    _known.clear()
    for sc in bpy.data.scenes:
        _guarded(sync)(sc)


# --- making one ----------------------------------------------------------------------------------------------------
def create(context):
    active = context.view_layer.objects.active
    parent = active if active is not None and active.select_get() else None
    if parent is not None and is_bevel(parent):
        parent = parent.parent
    probe = _new_row(parent, "Bevel")
    tg = targets(probe)
    name = _free_name(tg)
    probe[MOD] = name
    if name != probe.name and parent is not None:
        probe.name = name
    _guarded(sync)(context.scene)
    return probe


# --- the Attribute Manager page: the modifier's own settings, laid out as Blender's Bevel panel ----------------------
def page(col, ob):
    m = modifier(ob)
    if m is None:
        col.label(text="Put it under an object or a group to bevel it", icon="INFO")
        return
    n = len(targets(ob))
    if n > 1:
        col.label(text=f"Bevels {n} objects", icon="INFO")
    col.row().prop(m, "affect", expand=True)
    col.separator()
    col.prop(m, "offset_type", text="Width Type")
    if m.offset_type == "PERCENT":
        col.prop(m, "width_pct", text="Amount")
    else:
        col.prop(m, "width", text="Amount")
    col.prop(m, "segments", text="Segments")
    col.separator()
    col.row().prop(m, "limit_method", expand=True)
    if m.limit_method == "ANGLE":
        col.prop(m, "angle_limit", text="Angle")
    elif m.limit_method == "VGROUP":
        col.prop_search(m, "vertex_group", m.id_data, "vertex_groups", text="Vertex Group")
    col.separator()
    col.label(text="Profile")
    col.row().prop(m, "profile_type", expand=True)
    if m.profile_type == "SUPERELLIPSE":
        col.prop(m, "profile", text="Shape", slider=True)
    else:
        col.template_curveprofile(m, "custom_profile")
    col.separator()
    col.label(text="Geometry")
    col.prop(m, "miter_outer", text="Miter Outer")
    col.prop(m, "miter_inner", text="Inner")
    if m.miter_inner == "MITER_ARC":
        col.prop(m, "spread")
    col.prop(m, "vmesh_method", text="Intersection Type")
    col.prop(m, "use_clamp_overlap")
    col.prop(m, "loop_slide")
    col.separator()
    col.label(text="Shading")
    col.prop(m, "harden_normals")
    row = col.row(heading="Mark")
    row.prop(m, "mark_seam", toggle=True)
    row.prop(m, "mark_sharp", toggle=True)
    col.prop(m, "material")
    col.prop(m, "face_strength_mode", text="Face Strength")


# --- registration (with Blenda mode: the rows exist only while it is on) -----------------------------------------
_HANDLERS = ((bpy.app.handlers.depsgraph_update_post, _on_update), (bpy.app.handlers.save_pre, _before_save),
             (bpy.app.handlers.save_post, _after_save), (bpy.app.handlers.load_post, _after_load))


def register():
    kinds.add(KIND, "Bevel", "MOD_BEVEL", create=create, tabs=[("OBJECT", "Object")], pages={"OBJECT": page},
              describe="Round off or cut the edges or corners of the object or group it sits under: Blender's Bevel "
                       "modifier (with an object or group selected, it goes under that)")
    kinds.create_button("deformers", "Bevel", KIND)
    kinds.menu_item("Create", "Bevel", KIND)
    for h, fn in _HANDLERS:
        if fn not in h:
            h.append(fn)
    try:
        for sc in bpy.data.scenes:
            _guarded(sync)(sc)
    except AttributeError:                             # registered before a file is open: load_post does it
        pass


def unregister():
    for h, fn in _HANDLERS:
        if fn in h:
            h.remove(fn)
    try:
        _guarded(remove_rows)()
    except Exception:
        pass
    kinds.KINDS.pop(KIND, None)
