# SPDX-License-Identifier: GPL-3.0-or-later
"""Variations: several versions of one scene, switched from the Variations tab beside Attributes.

The Default variation is the scene itself. Every other variation hangs under Default or under another variation and
keeps only what it changes: one value per setting, found by the item it belongs to (a number kept on the item, so
renaming it breaks nothing) and the setting's path on that item. A variation shows everything its parents change, and
its own changes win over theirs. Default keeps a copy of every value any variation changes, so switching back and
forth loses nothing.

The scene always shows the active variation. Switching first stores what the scene shows into whoever owns each
value (the active variation, the nearest parent that changes it, or Default's copy), then writes the values of the
variation switched to. With Record Changes on, every edit made while a variation other than Default is active becomes
a change of that variation, the way auto-keying records keys. Each variation can also pick its own camera and render
setting; left empty, it uses its parent's.

Everything lives in the scene's own properties, so undo and the saved .blend keep it, and a file opens with its
variations intact. Settings with keys or drivers stay out of variations: their animation decides their value."""
import json

import bpy

UID = "b4d_uid"
DEFAULT = 0
TAGS = "@tags"                 # an object's materials and Material tag settings, as one value
ANIM = "@anim"                 # the keys an item plays (its action), as one value: a variation can have its own
MISSING = object()
KINDS = {"OB": "objects", "LA": "lights", "CA": "cameras", "CU": "curves", "MA": "materials", "WO": "worlds",
         "CO": "collections", "SC": "scenes", "IM": "images", "NT": "node_groups", "AC": "actions"}
WATCHED = ("OB", "LA", "CA", "CU", "MA", "WO", "CO", "SC")      # what Record Changes looks at
OBJECT_PROPS = ("location", "rotation_euler", "scale", "hide_viewport", "hide_render", "visible_camera", "color")
SCENE_PROPS = ("frame_start", "frame_end", "world")
SCENE_PATHS = []               # [fn(scene) -> paths]: more of the scene's settings a variation can keep (layers.py)
# the Attribute Manager's fields that show a Blender setting another way: a change is kept on the setting itself
SHOWN_AS = {"b4d_pos": "location", "b4d_rot": "rotation_euler", "b4d_scale": "scale", "b4d_size": "scale"}
SKIP = {"name", "name_full", "users", "use_fake_user", "use_extra_user", "is_evaluated", "original", "session_uid",
        "is_missing", "is_runtime_data", "is_editmode", "tag", "is_library_indirect", "library_weak_reference",
        "show_expanded", "is_active", "is_override_data", "rna_type", "b4d_om_closed", "b4d_trace_index",
        "b4d_vor_source_index", "b4d_pos", "b4d_rot", "b4d_scale", "b4d_size", "wired"}

# Blenda's own notes on an item that are not settings: what a manager has selected, the Object Manager's order,
# what made or owns an item. A variation never keeps these.
BOOKKEEPING = {"b4d_mm_sel", "b4d_om_order", "b4d_preview", "b4d_internal", "b4d_owner", "b4d_consumed", "b4d_kids",
               "b4d_body_i", "b4d_body_of", "b4d_spring_of", "b4d_key", "b4d_asset", "b4d_deformer"}

# how a node sits in the node editor, not how the material looks
NODE_LAYOUT = {"location", "location_absolute", "width", "height", "hide", "color", "use_custom_color", "select",
               "show_options", "show_preview", "show_texture", "label", "parent", "warning_propagation"}

_snap = {}                     # item pointer -> {path: value}: what the scene held at the last look
_quiet = [False]               # our own writes are not edits
_seen = {"camera": None, "render": None}
_ids = {}                      # "OB:uid" -> item, rebuilt when an item goes missing
_keys = {}                     # action pointer -> its keys at the last look (_fingerprint)


# --- the list of variations ----------------------------------------------------------------------------------------

def items(scene):
    return scene.b4d_variations


def ensure(scene):
    """The Default variation: the scene as it is. Writes data: never call while drawing."""
    if len(items(scene)):
        return items(scene)[0]
    v = items(scene).add()
    v.name, v.uid, v.parent = "Default", DEFAULT, -1
    scene.b4d_var_active = DEFAULT
    return v


def find(scene, uid):
    return next((v for v in items(scene) if v.uid == uid), None)


def index_of(scene, uid):
    return next((i for i, v in enumerate(items(scene)) if v.uid == uid), -1)


def chain(scene, uid):
    """The variation, its parent, ..., Default."""
    out, v = [], find(scene, uid)
    while v is not None and len(out) <= len(items(scene)):
        out.append(v)
        v = find(scene, v.parent) if v.parent >= 0 else None
    return out


def depth(scene, v):
    return len(chain(scene, v.uid)) - 1


def descendants(scene, uid):
    out = []
    for v in items(scene):
        if v.parent == uid:
            out.append(v.uid)
            out += descendants(scene, v.uid)
    return out


def active(scene):
    return find(scene, scene.b4d_var_active) or (items(scene)[0] if len(items(scene)) else None)


def in_use(scene=None):
    scene = scene or bpy.context.scene
    return len(getattr(scene, "b4d_variations", ())) > 1


def changes(v):
    try:
        return json.loads(v.changes or "{}")
    except ValueError:
        return {}


def _put(v, d):
    _quiet[0] = True
    try:
        v.changes = json.dumps(d, separators=(",", ":"), sort_keys=True)
    finally:
        _quiet[0] = False


def base(scene):
    try:
        return json.loads(scene.b4d_var_base or "{}")
    except ValueError:
        return {}


def _put_base(scene, d):
    _quiet[0] = True
    try:
        scene.b4d_var_base = json.dumps(d, separators=(",", ":"), sort_keys=True)
    finally:
        _quiet[0] = False


# --- items and values ----------------------------------------------------------------------------------------------

TYPES = {"OB": "Object", "LA": "Light", "CA": "Camera", "CU": "Curve", "MA": "Material", "WO": "World",
         "CO": "Collection", "SC": "Scene", "IM": "Image", "NT": "NodeTree", "AC": "Action"}
_next = [0]                    # the next free item number; 0 = not counted yet


def kind_of(idb):
    for k, t in TYPES.items():
        if isinstance(idb, getattr(bpy.types, t)):
            return k
    return None


def uid_of(idb, make=True):
    u = idb.get(UID)
    if u is None and make:
        if not _next[0]:
            _next[0] = max([int(x.get(UID, 0)) for c in KINDS.values() for x in getattr(bpy.data, c)] + [0]) + 1
        u = _next[0]
        _next[0] += 1
        idb[UID] = u
    return u


def ref_of(idb):
    k = kind_of(idb)
    return f"{k}:{uid_of(idb)}" if k else None


def lookup(ref):
    """The item a reference names, or None. A copy that carries its original's number gets a new one."""
    idb = _ids.get(ref)
    try:
        if idb is not None and ref_of(idb) == ref:
            return idb
    except ReferenceError:
        pass
    _ids.clear()
    for k, coll in KINDS.items():
        for x in getattr(bpy.data, coll):
            u = x.get(UID)
            if u is None:
                continue
            r = f"{k}:{u}"
            if r in _ids and _ids[r] is not x:
                del x[UID]                      # a duplicate: it gets its own number when it is next used
                continue
            _ids[r] = x
    return _ids.get(ref)


def make_key(idb, path):
    r = ref_of(idb)
    return f"{r}\t{path}" if r else None


def split_key(key):
    ref, _t, path = key.partition("\t")
    return ref, path


def plain(v):
    """A value as JSON can keep it, or MISSING."""
    if isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, bpy.types.ID):
        r = ref_of(v)
        return {"id": r} if r else MISSING
    if v is None or isinstance(v, bpy.types.bpy_struct):
        return MISSING
    try:
        seq = list(v)
    except TypeError:
        return MISSING
    if not seq or len(seq) > 4 or not all(isinstance(x, (int, float, bool)) for x in seq):
        return MISSING
    return seq


def same(a, b):
    if isinstance(a, dict) or isinstance(b, dict):
        return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(a) - float(b)) < 1e-6
        except (TypeError, ValueError):
            return False
    return a == b


def _split(path):
    """('parent path', 'last step') at the last '.' or '[' outside brackets and quotes."""
    level, quote, cut = 0, None, -1
    for i, ch in enumerate(path):
        if quote:
            if ch == quote and path[i - 1] != "\\":
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "[":
            if level == 0:
                cut = i
            level += 1
        elif ch == "]":
            level -= 1
        elif ch == "." and level == 0:
            cut = i
    if cut < 0:
        return "", path
    return path[:cut], (path[cut + 1:] if path[cut] == "." else path[cut:])


def _tags_read(ob):
    if not hasattr(getattr(ob, "data", None), "materials"):
        return MISSING
    mats = [ref_of(s.material) if s.material is not None else "" for s in ob.material_slots]
    sets = []
    for t in getattr(ob, "b4d_mat_tags", ()):
        st = {}
        for p in t.bl_rna.properties:
            if p.is_readonly or p.identifier in SKIP or p.type not in ("BOOLEAN", "INT", "FLOAT", "ENUM"):
                continue
            v = plain(getattr(t, p.identifier))
            if v is not MISSING:
                st[p.identifier] = v
        sets.append(st)
    return {"m": mats, "s": sets}


def _tags_write(ob, value):
    mats = [lookup(r) if r else None for r in value.get("m", [])]
    if len(ob.material_slots) != len(mats):
        ob.data.materials.clear()
        for m in mats:
            ob.data.materials.append(m)
    for slot, m in zip(ob.material_slots, mats):
        if slot.material != m:
            slot.material = m
    try:
        from . import material_tag
    except ImportError:
        material_tag = None
    if material_tag is not None and hasattr(ob, "b4d_mat_tags"):
        material_tag.ensure(ob)
        for t, st in zip(ob.b4d_mat_tags, value.get("s", [])):
            for k, v in st.items():
                try:
                    if not same(plain(getattr(t, k)), v):
                        setattr(t, k, v)
                except (AttributeError, TypeError, ValueError):
                    pass
        for i in range(len(ob.b4d_mat_tags)):
            material_tag._push(ob, i)
    ob.update_tag()
    return True


def read(idb, path):
    if path == TAGS:
        return _tags_read(idb)
    if path == ANIM:
        return _anim_read(idb)
    try:
        v = idb.path_resolve(path)
    except (ValueError, AttributeError, KeyError, TypeError):
        return MISSING
    if v is None:                                   # a link that points at nothing
        parent_path, last = _split(path)
        try:
            parent = idb.path_resolve(parent_path) if parent_path else idb
            p = parent.bl_rna.properties.get(last)
        except (ValueError, AttributeError, KeyError):
            return MISSING
        return {"id": ""} if p is not None and p.type == "POINTER" and not p.is_readonly else MISSING
    return plain(v)


def write(idb, path, value):
    if isinstance(value, dict) and "id" in value:
        value = lookup(value["id"]) if value["id"] else None
    if path == ANIM:
        return _anim_write(idb, value)
    if path == TAGS:
        try:
            return _tags_write(idb, value)
        except (AttributeError, TypeError, ValueError, RuntimeError) as ex:
            print("Blenda variations: materials:", ex)
            return False
    parent_path, last = _split(path)
    try:
        parent = idb.path_resolve(parent_path) if parent_path else idb
        if last.startswith("["):
            key = last[1:-1]
            if key[:1] in "\"'":
                parent[key[1:-1].replace('\\"', '"')] = value
            else:
                parent[int(key)] = value
        else:
            setattr(parent, last, value)
    except (ValueError, AttributeError, KeyError, TypeError, IndexError, RuntimeError):
        return False
    if isinstance(idb, bpy.types.Object):
        idb.update_tag()
    elif isinstance(idb, (bpy.types.Material, bpy.types.World)):
        idb.update_tag()
    return True


# --- animation: which keys an item plays -----------------------------------------------------------------------

def anim_holder(idb):
    """What carries an item's keys: a material's or world's node values are keyed on its node tree."""
    if isinstance(idb, (bpy.types.Material, bpy.types.World)):
        return idb.node_tree
    if isinstance(idb, (bpy.types.Scene, bpy.types.Collection, bpy.types.Image, bpy.types.Action)):
        return None
    return idb if hasattr(idb, "animation_data") else None


def action_of(idb):
    h = anim_holder(idb)
    ad = getattr(h, "animation_data", None) if h is not None else None
    return ad.action if ad is not None else None


def _anim_read(idb):
    if anim_holder(idb) is None:
        return MISSING
    act = action_of(idb)
    return {"id": ref_of(act) if act is not None else ""}


def _anim_write(idb, act):
    h = anim_holder(idb)
    if h is None:
        return False
    ad = h.animation_data
    if act is None:
        if ad is not None and ad.action is not None:
            ad.action = None
    else:
        ad = ad or h.animation_data_create()
        if ad.action is not act:
            ad.action = act
        if getattr(ad, "action_slot", MISSING) is None:     # Blender 4.4+: the keys sit in a slot of the action
            slots = list(getattr(ad, "action_suitable_slots", ()))
            if slots:
                ad.action_slot = slots[0]
    h.update_tag()
    if h is not idb:
        idb.update_tag()
    _frame_due[0] = True
    return True


_frame_due = [False]           # an item's keys changed: evaluate the frame again so its animated values show


def _bags(act):
    """(slot name, the channels of that slot) for every slot of an action (Blender 4.4+), or the old single list."""
    try:
        for layer in act.layers:
            for strip in layer.strips:
                for bag in strip.channelbags:
                    yield bag.slot.identifier, bag
    except AttributeError:
        yield "", act


def _action_paths(act):
    out = set()
    for _slot, bag in _bags(act):
        out.update(fc.data_path for fc in bag.fcurves)
    return out


_KEY_FLOATS = ("co", "handle_left", "handle_right")
_KEY_ENUMS = ("interpolation", "handle_left_type", "handle_right_type", "easing")


def _fingerprint(act):
    """Every key of an action, to notice an edit and to put the keys back."""
    out = {}
    for slot, bag in _bags(act):
        for fc in bag.fcurves:
            kp = fc.keyframe_points
            n = len(kp)
            d = {}
            for a in _KEY_FLOATS:
                buf = [0.0] * (2 * n)
                kp.foreach_get(a, buf)
                d[a] = tuple(buf)
            for a in _KEY_ENUMS:
                d[a] = tuple(getattr(k, a) for k in kp)
            d["extrapolation"] = fc.extrapolation
            out[(slot, fc.data_path, fc.array_index)] = d
    return out


def _restore_keys(act, fp):
    """Put an action's keys back as they were (an edit made in a variation went to that variation's own copy)."""
    for slot, bag in list(_bags(act)):
        for fc in list(bag.fcurves):
            if (slot, fc.data_path, fc.array_index) not in fp:
                bag.fcurves.remove(fc)
        have = {(fc.data_path, fc.array_index): fc for fc in bag.fcurves}
        for (s, path, index), d in fp.items():
            if s != slot:
                continue
            fc = have.get((path, index)) or bag.fcurves.new(path, index=index)
            kp = fc.keyframe_points
            n = len(d["co"]) // 2
            kp.clear()
            kp.add(n)
            for a in _KEY_FLOATS:
                kp.foreach_set(a, d[a])
            for a in _KEY_ENUMS:
                for k, x in zip(kp, d[a]):
                    setattr(k, a, x)
            fc.extrapolation = d["extrapolation"]
            fc.update()


def _own_copy(act, v):
    """A copy of `act` for variation v, kept in the file while no one plays it."""
    c = act.copy()
    if UID in c:
        del c[UID]                                   # the copy gets its own number; the original keeps its number
    c.name = f"{act.name} ({v.name})"
    c["b4d_var_copy"] = True
    c.use_fake_user = True
    return c


def _referenced(scene):
    out = set()
    for d in [base(scene)] + [changes(v) for v in items(scene)]:
        for k, x in d.items():
            if split_key(k)[1] == ANIM and isinstance(x, dict) and x.get("id"):
                out.add(x["id"])
    return out


def keep_actions(scene):
    """Every set of keys some variation plays stays in the file while another variation is shown (a fake user);
    copies no variation needs any more are deleted."""
    refs = _referenced(scene)
    for act in list(bpy.data.actions):
        r = act.get(UID)
        used = r is not None and f"AC:{r}" in refs
        if used:
            if not act.use_fake_user:
                act.use_fake_user = True
                act["b4d_var_kept"] = True
        elif act.get("b4d_var_copy") or act.get("b4d_var_kept"):
            if act.get("b4d_var_kept"):
                act.use_fake_user = False
                del act["b4d_var_kept"]
            if act.get("b4d_var_copy"):
                act.use_fake_user = False
                if act.users == 0:
                    bpy.data.actions.remove(act)


def _anim_users(act):
    """The watched items that play this action now."""
    out = []
    for k in WATCHED:
        for idb in getattr(bpy.data, KINDS[k]):
            if action_of(idb) == act:
                out.append(idb)
    return out


def _check_keys(scene, v, allc, b):
    """An edit to keys this variation only inherits gives it its own copy of them; the shared keys are put back, so
    Default and the other variations keep theirs (new keys on an item without any are an ordinary change)."""
    changed = False
    for act in list(bpy.data.actions):
        p = act.as_pointer()
        now = _fingerprint(act)
        old = _keys.get(p)
        _keys[p] = now
        if old is None or old == now or act.get("b4d_var_copy") and act.get("b4d_var_for") == v.uid:
            continue
        users = _anim_users(act)
        if not users or "ANIMATION" not in scene.b4d_var_what:
            continue
        ref = ref_of(act)
        if any(allc[v.uid].get(make_key(u, ANIM)) == {"id": ref} for u in users):
            continue                                 # already this variation's own keys
        c = _own_copy(act, v)
        c["b4d_var_for"] = v.uid
        _quiet[0] = True
        try:
            _restore_keys(act, old)
            for u in users:
                key = make_key(u, ANIM)
                if key not in b:
                    b[key] = {"id": ref}
                allc[v.uid][key] = {"id": ref_of(c)}
                _anim_write(u, c)
                if u.as_pointer() in _snap:
                    _snap[u.as_pointer()][ANIM] = {"id": ref_of(c)}
        finally:
            _quiet[0] = False
        _keys[p] = old
        _keys[c.as_pointer()] = _fingerprint(c)
        changed = True
    return changed


def own_animation(scene, uid, idb, allc=None, b=None):
    """Give variation uid its own copy of the keys it shows for idb. Returns False when there are none."""
    v = find(scene, uid)
    key = make_key(idb, ANIM) if v is not None and uid != DEFAULT else None
    if key is None or anim_holder(idb) is None:
        return False
    put = allc is None
    if put:
        capture(scene)
        allc, b = _all(scene), base(scene)
    if key in allc[uid]:
        return True
    shown = read(idb, ANIM) if scene.b4d_var_active == uid else value_for(scene, uid, key, allc, b)
    act = lookup(shown["id"]) if isinstance(shown, dict) and shown.get("id") else None
    if act is None:
        return False
    c = _own_copy(act, v)
    c["b4d_var_for"] = uid
    if key not in b:                                 # no variation had its own: what it showed were Default's keys
        b[key] = shown
    allc[uid][key] = {"id": ref_of(c)}
    if scene.b4d_var_active == uid:
        _quiet[0] = True
        try:
            _anim_write(idb, c)
        finally:
            _quiet[0] = False
    if put:
        _put_base(scene, b)
        _put(v, allc[uid])
        keep_actions(scene)
        refresh()
        redraw()
    return True


def _frame_again(scene):
    if _frame_due[0]:
        _frame_due[0] = False
        scene.frame_set(scene.frame_current)


# --- which settings of an item a variation may change ----------------------------------------------------------

def _esc(name):
    return bpy.utils.escape_identifier(name)


def _links_item(p):
    cls = getattr(bpy.types, getattr(p.fixed_type, "identifier", ""), None)
    return isinstance(cls, type) and any(issubclass(cls, getattr(bpy.types, t)) for t in
                                         ("Object", "Material", "Image", "World", "Collection", "NodeTree"))


def _simple(struct, prefix, out, level=0, own_only=False):
    for p in struct.bl_rna.properties:
        ident = p.identifier
        if ident in SKIP or ident.startswith(("is_", "bl_")) or (own_only and not ident.startswith("b4d_")):
            continue
        if p.type == "POINTER":
            try:
                sub = getattr(struct, ident)
            except AttributeError:
                continue
            if isinstance(sub, bpy.types.PropertyGroup) and level < 2:
                _simple(sub, prefix + ident + ".", out, level + 1)
            elif not p.is_readonly and _links_item(p):
                out.append(prefix + ident)
            continue
        if p.is_readonly or p.type not in ("BOOLEAN", "INT", "FLOAT", "ENUM", "STRING" if own_only else "-"):
            continue
        if p.type == "ENUM" and p.is_enum_flag:
            continue
        if getattr(p, "array_length", 0) > 4 or tuple(getattr(p, "array_dimensions", (0,)))[1:2] not in ((0,), ()):
            continue
        out.append(prefix + ident)


def _custom(struct, out):
    try:
        keys = list(struct.keys())
    except (TypeError, AttributeError):
        return
    for k in keys:
        if k == UID or k.startswith(("_", "b4d_tag_", "b4d_type", "b4d_var")) or k == "cycles" \
                or k in BOOKKEEPING or k.endswith("_sig"):
            continue
        if plain(struct[k]) is not MISSING:
            out.append('["%s"]' % _esc(k))


def paths_of(idb):
    out = []
    if isinstance(idb, bpy.types.Object):
        out.extend(OBJECT_PROPS)
        _simple(idb, "", out, 1, own_only=True)       # Blenda's own settings on the object (Enabled, dots, ...)
        if hasattr(getattr(idb, "data", None), "materials"):
            out.append(TAGS)
        _custom(idb, out)
        for m in idb.modifiers:
            pre = 'modifiers["%s"]' % _esc(m.name)
            out.extend((pre + ".show_viewport", pre + ".show_render"))
            if m.type == "NODES":
                ng = m.node_group
                if ng is None:
                    continue
                props = getattr(getattr(m, "properties", None), "inputs", None)
                for it in ng.interface.items_tree:
                    if getattr(it, "item_type", "") != "SOCKET" or it.in_out != "INPUT":
                        continue
                    if props is not None:                 # Blender 5: m.properties.inputs.<id>.value
                        if getattr(props, it.identifier, None) is not None:
                            out.append("%s.properties.inputs.%s.value" % (pre, it.identifier))
                    elif it.identifier in m.keys():
                        out.append('%s["%s"]' % (pre, it.identifier))
            else:
                _simple(m, pre + ".", out, 1)
        for c in idb.constraints:
            _simple(c, 'constraints["%s"].' % _esc(c.name), out, 1)
        out.append(ANIM)
    elif isinstance(idb, (bpy.types.Material, bpy.types.World)):
        _custom(idb, out)
        if idb.node_tree is not None:
            for n in idb.node_tree.nodes:
                pre = 'node_tree.nodes["%s"].' % _esc(n.name)
                mine = []
                _simple(n, pre, mine, 1)
                out.extend(q for q in mine if q[len(pre):] not in NODE_LAYOUT)
                for i, s in enumerate(n.inputs):
                    if not s.is_linked and hasattr(s, "default_value"):
                        out.append(pre + "inputs[%d].default_value" % i)
        if isinstance(idb, bpy.types.Material):
            out.append("diffuse_color")
        if idb.node_tree is not None:
            out.append(ANIM)
    elif isinstance(idb, bpy.types.Collection):
        out.extend(("hide_viewport", "hide_render", "hide_select"))
    elif isinstance(idb, bpy.types.Scene):
        out.extend(SCENE_PROPS)
        for fn in SCENE_PATHS:
            out.extend(fn(idb))
    else:
        _simple(idb, "", out, 1)
        _custom(idb, out)
        if anim_holder(idb) is not None:
            out.append(ANIM)
    return out


def animated(idb):
    """Paths with keys or drivers."""
    h = anim_holder(idb)
    ad = getattr(h, "animation_data", None) if h is not None else None
    if ad is None:
        return set()
    pre = "node_tree." if h is not idb else ""
    out = {pre + d.data_path for d in ad.drivers}
    if ad.action is not None:
        out.update(pre + p for p in _action_paths(ad.action))
    return out


def snapshot(idb):
    skip = animated(idb)
    out = {}
    for path in paths_of(idb):
        if path in skip:
            continue
        v = read(idb, path)
        if v is not MISSING:
            out[path] = v
    return out


# --- switching -----------------------------------------------------------------------------------------------------

def owner(scene, uid, key, all_changes):
    """The variation whose value the scene shows for `key` while `uid` is active, or None for Default's copy."""
    for v in chain(scene, uid):
        if v.uid != DEFAULT and key in all_changes[v.uid]:
            return v.uid
    return None


def value_for(scene, uid, key, all_changes, b):
    o = owner(scene, uid, key, all_changes)
    return all_changes[o][key] if o is not None else b.get(key, MISSING)


def _camera_ref(scene):
    return scene.camera


def _render_name(scene):
    sets = getattr(scene, "b4d_rsets", None)
    i = getattr(scene, "b4d_rs_loaded", -1)
    return sets[i].name if sets is not None and 0 <= i < len(sets) else ""


def camera_for(scene, uid):
    for v in chain(scene, uid):
        if v.camera is not None or v.uid == DEFAULT:
            return v.camera
    return None


def render_for(scene, uid):
    for v in chain(scene, uid):
        if v.render or v.uid == DEFAULT:
            return v.render
    return ""


def _all(scene):
    return {v.uid: changes(v) for v in items(scene)}


def capture(scene):
    """Store what the scene shows into whoever owns each value for the active variation."""
    if not len(items(scene)):
        return
    allc, b = _all(scene), base(scene)
    uid = scene.b4d_var_active
    dirty = set()
    for key in list(b):
        ref, path = split_key(key)
        idb = lookup(ref)
        if idb is None or path in animated(idb):
            continue
        v = read(idb, path)
        if v is MISSING:
            continue
        o = owner(scene, uid, key, allc)
        if o is None:
            if not same(b[key], v):
                b[key] = v
                dirty.add("base")
        elif not same(allc[o][key], v):
            allc[o][key] = v
            dirty.add(o)
    if "base" in dirty:
        _put_base(scene, b)
    for v in items(scene):
        if v.uid in dirty:
            _put(v, allc[v.uid])
    if uid == DEFAULT:
        d = items(scene)[0]
        _quiet[0] = True
        try:
            if d.camera != scene.camera:
                d.camera = scene.camera
            if d.render != _render_name(scene):
                d.render = _render_name(scene)
        finally:
            _quiet[0] = False


def _apply_camera(scene, cam):
    if cam is not None and scene.camera is not cam:
        scene.camera = cam


def _apply_render(scene, name):
    sets = getattr(scene, "b4d_rsets", None)
    if not name or sets is None:
        return
    i = next((i for i, r in enumerate(sets) if r.name == name), None)
    if i is not None and scene.b4d_rs_loaded != i:
        scene.b4d_rs_index = i                     # Render Settings stores the old setting and loads this one


def activate(scene, uid, store=True):
    """Show variation uid. store=False: the scene's values were already stored (the tree just changed)."""
    ensure(scene)
    if find(scene, uid) is None:
        return False
    if store:
        sweep(scene)
    _quiet[0] = True
    try:
        if store:
            capture(scene)
        allc, b = _all(scene), base(scene)
        for key in b:
            ref, path = split_key(key)
            idb = lookup(ref)
            if idb is None:
                continue
            v = value_for(scene, uid, key, allc, b)
            if v is MISSING:
                continue
            now = read(idb, path)
            if now is MISSING or not same(now, v):
                write(idb, path, v)
        scene.b4d_var_active = uid
        _apply_camera(scene, camera_for(scene, uid))
        _apply_render(scene, render_for(scene, uid))
        keep_actions(scene)
        _frame_again(scene)
    finally:
        _quiet[0] = False
    refresh()
    redraw()
    return True


# --- editing the list ----------------------------------------------------------------------------------------------

def _unique(scene, name):
    names = {v.name for v in items(scene)}
    if name not in names:
        return name
    i = 1
    while f"{name}.{i}" in names:
        i += 1
    return f"{name}.{i}"


def new(scene, parent=DEFAULT, name="Variation"):
    """A variation under `parent`, placed after the parent's last one; it becomes the active one."""
    ensure(scene)
    if find(scene, parent) is None:
        parent = DEFAULT
    capture(scene)
    scene.b4d_var_next = max(scene.b4d_var_next, max(v.uid for v in items(scene)) + 1)
    uid = scene.b4d_var_next
    scene.b4d_var_next += 1
    after = [index_of(scene, parent)] + [index_of(scene, u) for u in descendants(scene, parent)]
    name = _unique(scene, name)
    v = items(scene).add()
    v.name, v.uid, v.parent = name, uid, parent
    items(scene).move(len(items(scene)) - 1, max(after) + 1)
    activate(scene, uid)
    scene.b4d_var_index = index_of(scene, uid)
    return uid


def delete(scene, uid):
    if uid == DEFAULT or find(scene, uid) is None:
        return
    gone = {uid, *descendants(scene, uid)}
    if scene.b4d_var_active in gone:
        activate(scene, find(scene, uid).parent)
    for u in gone:
        i = index_of(scene, u)
        if i >= 0:
            items(scene).remove(i)
    _prune(scene)
    scene.b4d_var_index = max(0, min(scene.b4d_var_index, len(items(scene)) - 1))
    redraw()


def _reorder(scene, order):
    """Put the list in this order of uids."""
    for i, uid in enumerate(order):
        j = index_of(scene, uid)
        if j != i:
            items(scene).move(j, i)


def move(scene, uid, step):
    """step -1 / 1: swap with the previous / next variation under the same parent; 0: move out to the parent's parent."""
    v = find(scene, uid)
    if v is None or uid == DEFAULT:
        return
    order = [x.uid for x in items(scene)]
    mine = [uid] + [u for u in order if u in set(descendants(scene, uid))]
    rest = [u for u in order if u not in mine]
    if step == 0:
        parent = find(scene, v.parent)
        if parent is None or parent.uid == DEFAULT:
            return
        active_uid = scene.b4d_var_active
        sweep(scene)
        _quiet[0] = True
        try:
            capture(scene)
        finally:
            _quiet[0] = False
        v.parent = parent.parent
        after = max(rest.index(u) for u in [parent.uid] + descendants(scene, parent.uid) if u in rest)
        _reorder(scene, rest[:after + 1] + mine + rest[after + 1:])
        activate(scene, active_uid, store=False)        # what it inherits changed
    else:
        sibs = [x.uid for x in items(scene) if x.parent == v.parent]
        j = sibs.index(uid) + step
        if not 0 <= j < len(sibs):
            return
        other = [sibs[j]] + [u for u in order if u in set(descendants(scene, sibs[j]))]
        rest = [u for u in rest if u not in other]
        at = order.index(min(mine[0], other[0], key=order.index))
        at = sum(1 for u in order[:at] if u in rest)
        _reorder(scene, rest[:at] + (mine + other if step < 0 else other + mine) + rest[at:])
    scene.b4d_var_index = index_of(scene, uid)
    redraw()


def _prune(scene):
    """Default keeps a copy only of what some variation still changes."""
    used = set()
    for v in items(scene):
        used.update(changes(v))
    keyed = {split_key(k)[0] for k in used if split_key(k)[1] == ANIM}   # an item with its own keys somewhere: Default
    b = base(scene)                                                      # keeps the values those keys drive
    used.update(k for k in b if split_key(k)[0] in keyed)
    if any(k not in used for k in b):
        _put_base(scene, {k: x for k, x in b.items() if k in used})
    keep_actions(scene)


def add_change(scene, uid, idb, path):
    """Make `path` of `idb` a change of variation `uid`, keeping the value that variation shows now. A keyed setting
    gives the variation its own copy of the item's keys."""
    return add_changes(scene, uid, [(idb, SHOWN_AS.get(path, path))]) > 0


ALWAYS = {"b4d_enabled", "b4d_vis_editor", "b4d_vis_render"}


def _at_default(owner, name):
    p = owner.bl_rna.properties.get(name)
    if p is None or p.type in ("POINTER", "COLLECTION"):
        return p is None or getattr(owner, name, None) is None
    v = getattr(owner, name, None)
    if getattr(p, "is_array", False):
        return list(v) == list(p.default_array)
    if p.type == "ENUM" and getattr(p, "is_enum_flag", False):
        return set(v) == set(p.default_flag)
    return v == p.default


def _group_unused(group):
    """True when none of a settings group's values was ever set: the object does not use that group."""
    stored = getattr(group, "bl_system_properties_get", None)     # Blender 5: what Python settings hold
    if stored is not None:
        d = stored()
        return d is None or not len(d.keys())
    return all(_at_default(group, q.identifier) for q in group.bl_rna.properties if q.identifier != "rna_type")


def _unused_own(x, path):
    """One of Blenda's own settings that this object does not use (still at its default, as a deformer's settings on a
    light): adding a whole object leaves those out. A group of settings is left out only when all of it is unused."""
    if not path.startswith("b4d_") or path in ALWAYS or "[" in path:
        return False
    head, _dot, rest = path.partition(".")
    if not rest:
        p = x.bl_rna.properties.get(path)
        if p is None:
            return False
        if p.type == "POINTER":
            return getattr(x, path, None) is None                    # an empty link: nothing to keep
        stored = getattr(x, "bl_system_properties_get", None)       # never set on this object: not used by it
        if stored is not None:
            d = stored()
            return d is None or path not in d.keys()
        return _at_default(x, path)
    group = getattr(x, head, None)
    if group is None or "." in rest or not hasattr(group, "bl_rna"):
        return False
    key = (x.as_pointer(), head)
    if key not in _unused_cache:
        _unused_cache[key] = _group_unused(group)
    return _unused_cache[key]


_unused_cache = {}


def element_paths(idb):
    """Every setting of an item a variation can keep, for adding the whole item: its keys as one value, not the
    keyed settings one by one. An object brings its light, camera or spline settings along."""
    out = []
    _unused_cache.clear()
    for x in [idb] + ([idb.data] if isinstance(idb, bpy.types.Object) and kind_of(getattr(idb, "data", None)) in
                      ("LA", "CA", "CU") else []):
        skip = animated(x)
        out.extend((x, p) for p in paths_of(x) if p not in skip and (p != ANIM or action_of(x) is not None)
                   and not _unused_own(x, p))
    return out


def add_changes(scene, uid, pairs):
    """Add (item, path) pairs to variation uid at once. Returns how many were added."""
    v = find(scene, uid)
    if v is None or uid == DEFAULT:
        return 0
    capture(scene)
    allc, b = _all(scene), base(scene)
    added = 0
    for idb, path in pairs:
        if path == ANIM or path in animated(idb):
            added += own_animation(scene, uid, idb, allc, b)
            continue
        key = make_key(idb, path)
        live = read(idb, path) if key is not None else MISSING
        if live is MISSING or key in allc[uid]:
            continue
        if key not in b:
            b[key] = live
        allc[uid][key] = live if scene.b4d_var_active == uid else value_for(scene, uid, key, allc, b)
        added += 1
    if added:
        _put_base(scene, b)
        _put(v, allc[uid])
        keep_actions(scene)
    refresh()
    redraw()
    return added


def keys_of_items(scene, uid, idbs):
    """The changes variation uid keeps for these items (and an object's light, camera or spline settings)."""
    refs = set()
    for idb in idbs:
        refs.add(ref_of(idb))
        if isinstance(idb, bpy.types.Object) and kind_of(getattr(idb, "data", None)) in ("LA", "CA", "CU"):
            refs.add(ref_of(idb.data))
    v = find(scene, uid)
    return [k for k in (changes(v) if v is not None else {}) if split_key(k)[0] in refs]


def remove_change(scene, uid, keys):
    """Take changes out of a variation: the scene shows what its parent gives. From Default, out of every one."""
    capture(scene)
    allc = _all(scene)
    targets = [u for u in allc if u != DEFAULT] if uid == DEFAULT else [uid]
    for u in targets:
        if any(k in allc[u] for k in keys):
            for k in keys:
                allc[u].pop(k, None)
            _put(find(scene, u), allc[u])
    b = base(scene)
    _quiet[0] = True
    try:
        for k in keys:
            ref, path = split_key(k)
            idb = lookup(ref)
            x = value_for(scene, scene.b4d_var_active, k, allc, b)
            if idb is not None and x is not MISSING:
                write(idb, path, x)
    finally:
        _quiet[0] = False
    _prune(scene)
    refresh()
    redraw()


def keys_of_button(context):
    """(item, path) of the field under the mouse, or None."""
    ptr, prop = getattr(context, "button_pointer", None), getattr(context, "button_prop", None)
    if ptr is None or prop is None:
        return None
    idb = ptr.id_data
    if idb is None or kind_of(idb) is None:
        return None
    if isinstance(ptr, bpy.types.ID):
        path = prop.identifier
    else:
        try:
            path = ptr.path_from_id(prop.identifier)
        except (ValueError, TypeError):
            return None
    if isinstance(ptr, bpy.types.Object) and ptr.bl_rna.properties.get(prop.identifier) is None:
        return None
    if getattr(ptr, "bl_rna", None) is not None and getattr(getattr(ptr, "bl_rna", None), "identifier", "") == "BLENDA4D_PG_mat_tag":
        return idb, TAGS
    return idb, SHOWN_AS.get(path, path)


# --- Record Changes ------------------------------------------------------------------------------------------------

def recording(scene):
    return scene.b4d_var_record and len(items(scene)) > 1 and scene.b4d_var_active != DEFAULT


def refresh():
    """Look at the scene again, so the next edit is measured from here."""
    _snap.clear()
    _ids.clear()
    _keys.clear()
    _next[0] = 0
    scene = bpy.context.scene
    if scene is None or not hasattr(scene, "b4d_variations") or not recording(scene):
        return
    for k in WATCHED:
        for idb in getattr(bpy.data, KINDS[k]):
            _snap[idb.as_pointer()] = snapshot(idb)
    _keys.clear()
    for act in bpy.data.actions:
        _keys[act.as_pointer()] = _fingerprint(act)
    _seen["camera"], _seen["render"] = scene.camera, _render_name(scene)


def _record(scene, v, idb, old, new, allc, b):
    changed = False
    for path, x in new.items():
        was = old.get(path, MISSING)
        if was is MISSING or same(was, x):
            continue
        key = make_key(idb, path)
        if key is None or category(key) not in scene.b4d_var_what:
            continue
        if key not in b:
            b[key] = was
        allc[v.uid][key] = x
        changed = True
        if path == ANIM:                               # keys made here: Default keeps the values they now drive
            for gone, y in old.items():
                k2 = make_key(idb, gone)
                if gone not in new and k2 not in b:
                    b[k2] = y
    return changed


def sweep(scene=None):
    """Compare every watched item with its last look and record what changed. Blender reports no update for hidden
    objects or for some edits (a material slot, a switched-off object), so this runs shortly after any edit and
    always before a switch or a save."""
    _sweep_due[0] = False
    scene = scene or bpy.context.scene
    if _quiet[0] or scene is None or not hasattr(scene, "b4d_variations") or not recording(scene):
        return
    if not _snap:
        refresh()
        return
    v = active(scene)
    allc, b = _all(scene), base(scene)
    changed = _check_keys(scene, v, allc, b)
    for k in WATCHED:
        for idb in getattr(bpy.data, KINDS[k]):
            p = idb.as_pointer()
            old = _snap.get(p)
            now = snapshot(idb)
            _snap[p] = now
            if old is not None:
                changed |= _record(scene, v, idb, old, now, allc, b)
    if changed:
        _put_base(scene, b)
        _put(v, allc[v.uid])
        keep_actions(scene)
        redraw()


_sweep_due = [False]


def _sweep_later():
    if _sweep_due[0]:
        try:
            sweep()
        except Exception as ex:                       # a failed look must never stop the timer's caller
            print("Blenda variations:", ex)
    return None


@bpy.app.handlers.persistent
def _on_update(scene, depsgraph):
    if _quiet[0] or not hasattr(scene, "b4d_variations") or not recording(scene):
        return
    if not _snap:
        refresh()
        return
    screen = getattr(bpy.context, "screen", None)
    if screen is not None and screen.is_animation_playing:
        return
    v = active(scene)
    allc, b = None, None
    changed = False
    if any(isinstance(getattr(up.id, "original", up.id), bpy.types.Action) for up in depsgraph.updates):
        allc, b = _all(scene), base(scene)
        changed |= _check_keys(scene, v, allc, b)
    for up in depsgraph.updates:
        idb = getattr(up.id, "original", up.id)
        if kind_of(idb) not in WATCHED:
            continue
        p = idb.as_pointer()
        now = snapshot(idb)
        old = _snap.get(p)
        _snap[p] = now
        if old is None:
            continue
        if allc is None:
            allc, b = _all(scene), base(scene)
        changed |= _record(scene, v, idb, old, now, allc, b)
    _quiet[0] = True
    try:
        if scene.camera != _seen["camera"] and "CAMERA" in scene.b4d_var_what:
            v.camera, changed = scene.camera, True
        rn = _render_name(scene)
        if rn != _seen["render"] and "RENDER" in scene.b4d_var_what:
            v.render, changed = rn, True
        _seen["camera"], _seen["render"] = scene.camera, rn
    finally:
        _quiet[0] = False
    if changed and allc is not None:
        _put_base(scene, b)
        _put(v, allc[v.uid])
        keep_actions(scene)
    if changed:
        redraw()
    if not _sweep_due[0] and not bpy.app.background:
        _sweep_due[0] = True
        bpy.app.timers.register(_sweep_later, first_interval=0.15)


@bpy.app.handlers.persistent
def _on_load(*_a):
    refresh()


@bpy.app.handlers.persistent
def _on_undo(*_a):
    refresh()
    redraw()


@bpy.app.handlers.persistent
def _on_save(*_a):
    scene = bpy.context.scene
    if scene is not None and in_use(scene):
        sweep(scene)
        _quiet[0] = True
        try:
            capture(scene)
        finally:
            _quiet[0] = False


def redraw():
    wm = getattr(bpy.context, "window_manager", None)
    for w in getattr(wm, "windows", ()):
        for a in w.screen.areas:
            if a.type == "PROPERTIES":
                a.tag_redraw()


# --- what the variation's own fields do ----------------------------------------------------------------------------

def _poll_camera(_self, ob):
    return ob.type == "CAMERA"


def _camera_picked(self, context):
    if _quiet[0]:
        return
    scene = self.id_data
    if self.uid in [v.uid for v in chain(scene, scene.b4d_var_active)]:
        _quiet[0] = True
        try:
            _apply_camera(scene, camera_for(scene, scene.b4d_var_active))
            _seen["camera"] = scene.camera
        finally:
            _quiet[0] = False


def _render_picked(self, context):
    if _quiet[0]:
        return
    scene = self.id_data
    if self.uid in [v.uid for v in chain(scene, scene.b4d_var_active)]:
        _quiet[0] = True
        try:
            _apply_render(scene, render_for(scene, scene.b4d_var_active))
            _seen["render"] = _render_name(scene)
        finally:
            _quiet[0] = False


def _renamed(self, context):
    if _quiet[0] or not self.name:
        return
    others = {v.name for v in self.id_data.b4d_variations if v != self}
    if self.name in others:
        _quiet[0] = True
        try:
            base_name, i = self.name, 1
            while f"{base_name}.{i}" in others:
                i += 1
            self.name = f"{base_name}.{i}"
        finally:
            _quiet[0] = False


class BLENDA4D_Variation(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Name", default="Variation", update=_renamed,
                                   description="The variation's name. Double-click to rename it")
    uid: bpy.props.IntProperty(default=0)
    parent: bpy.props.IntProperty(default=-1, description="The variation this one hangs under")
    camera: bpy.props.PointerProperty(type=bpy.types.Object, poll=_poll_camera, update=_camera_picked, name="Camera",
                                      description="The camera this variation renders through. Empty: the parent's camera")
    render: bpy.props.StringProperty(name="Render Setting", update=_render_picked,
                                     description="The render setting this variation uses. Empty: the parent's")
    changes: bpy.props.StringProperty(default="{}", description="What this variation changes, kept as text")


# --- operators -----------------------------------------------------------------------------------------------------

class BLENDA4D_OT_var_switch(bpy.types.Operator):
    bl_idname = "blenda4d.var_switch"
    bl_label = "Switch to Variation"
    bl_description = ("Show this variation: the scene takes on its changes and those of the variations above it; "
                      "everything else stays as in Default")
    bl_options = {"REGISTER", "UNDO"}
    uid: bpy.props.IntProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        scene = context.scene
        activate(scene, self.uid)
        scene.b4d_var_index = max(0, index_of(scene, self.uid))
        return {"FINISHED"}


class BLENDA4D_OT_var_new(bpy.types.Operator):
    bl_idname = "blenda4d.var_new"
    bl_label = "New Variation"
    bl_description = ("Make a new variation: another version of this scene (objects moved or hidden, other "
                      "materials, another camera or render setting). It is shown at once, so what you change next "
                      "belongs to it; Default keeps the scene as it was")
    bl_options = {"REGISTER", "UNDO"}
    child: bpy.props.BoolProperty(options={"SKIP_SAVE"}, name="Child",
                                  description="Put it under the selected variation, so it starts with that "
                                              "variation's changes and adds its own")

    def execute(self, context):
        scene = context.scene
        ensure(scene)
        parent = DEFAULT
        if self.child and 0 <= scene.b4d_var_index < len(items(scene)):
            parent = items(scene)[scene.b4d_var_index].uid
        new(scene, parent)
        return {"FINISHED"}


class BLENDA4D_OT_var_delete(bpy.types.Operator):
    bl_idname = "blenda4d.var_delete"
    bl_label = "Delete Variation"
    bl_description = ("Delete the selected variation and the ones under it. The scene goes back to what the "
                      "variation above it shows. Default cannot be deleted")
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        s = context.scene
        return hasattr(s, "b4d_variations") and 0 < s.b4d_var_index < len(s.b4d_variations)

    def execute(self, context):
        scene = context.scene
        delete(scene, items(scene)[scene.b4d_var_index].uid)
        return {"FINISHED"}


class BLENDA4D_OT_var_remove_change(bpy.types.Operator):
    bl_idname = "blenda4d.var_remove_change"
    bl_label = "Remove Change"
    bl_description = "Take this change out of the variation: the setting shows the value of the variation above it again"
    bl_options = {"REGISTER", "UNDO"}
    key: bpy.props.StringProperty(options={"SKIP_SAVE"})

    def execute(self, context):
        scene = context.scene
        if 0 <= scene.b4d_var_index < len(items(scene)):
            remove_change(scene, items(scene)[scene.b4d_var_index].uid, [self.key])
        return {"FINISHED"}


class BLENDA4D_OT_var_button(bpy.types.Operator):
    bl_idname = "blenda4d.var_button"
    bl_label = "Add to Variation"
    bl_description = ("Keep this setting per variation: the variation shown now gets its own value for it, and "
                      "switching to another variation shows that one's value. On a keyed setting the variation gets "
                      "its own copy of the item's keys, to change without touching Default's")
    bl_options = {"REGISTER", "UNDO"}
    remove: bpy.props.BoolProperty(options={"SKIP_SAVE"})

    @classmethod
    def description(cls, context, props):
        if props.remove:
            return ("Stop keeping this setting per variation: the variation shown now gives up its own value, and the "
                    "value of the variation above it (or Default's) shows again. On a keyed setting it gives up its "
                    "own keys and plays the inherited ones again")
        return cls.bl_description

    @classmethod
    def poll(cls, context):
        s = context.scene
        return hasattr(s, "b4d_variations") and in_use(s) and s.b4d_var_active != DEFAULT

    def execute(self, context):
        hit = keys_of_button(context)
        if hit is None:
            return {"CANCELLED"}
        scene = context.scene
        idb, path = hit
        if path in animated(idb):                      # a keyed setting: the variation's own keys, as a whole
            path = ANIM
        if self.remove:
            remove_change(scene, scene.b4d_var_active, [make_key(idb, path)])
        elif not add_change(scene, scene.b4d_var_active, idb, path):
            self.report({"INFO"}, "This setting cannot change per variation")
            return {"CANCELLED"}
        return {"FINISHED"}


def _button_menu(self, context):
    s = context.scene
    if not hasattr(s, "b4d_variations") or not in_use(s) or s.b4d_var_active == DEFAULT:
        return
    hit = keys_of_button(context)
    if hit is None:
        return
    key = make_key(hit[0], ANIM if hit[1] in animated(hit[0]) else hit[1])
    owned = key in changes(active(s))
    self.layout.separator()
    if owned:
        op = self.layout.operator("blenda4d.var_button", text="Remove from Variation", icon="X")
        op.remove = True
    else:
        self.layout.operator("blenda4d.var_button", text="Add to Variation", icon="ADD")


# --- whole objects and materials: right-click in the Object and Material Managers, or drag into the Variations ------

def _picked(context, what):
    if what == "MATERIAL":
        from . import matman
        m = matman.current(context)
        return [m] if m is not None else []
    obs = list(context.selected_objects)
    if what == "CHILDREN":
        obs += [c for o in list(obs) for c in o.children_recursive if c not in obs]
    return obs


class BLENDA4D_OT_var_items(bpy.types.Operator):
    bl_idname = "blenda4d.var_items"
    bl_label = "Add to Variation"
    bl_options = {"REGISTER", "UNDO"}
    what: bpy.props.EnumProperty(items=(("OBJECTS", "Objects", ""), ("CHILDREN", "With Children", ""),
                                        ("MATERIAL", "Material", "")), options={"SKIP_SAVE"})
    remove: bpy.props.BoolProperty(options={"SKIP_SAVE"})

    @classmethod
    def description(cls, context, props):
        thing = "material" if props.what == "MATERIAL" else "selected objects"
        if props.remove:
            return (f"Take the {thing} out of the variation shown now: every setting it kept for them goes back to the "
                    "value of the variation above it (or Default's). Pick a variation other than Default first")
        more = " and every object under them" if props.what == "CHILDREN" else ""
        keys = "its node settings and keys" if props.what == "MATERIAL" else \
            "position, visibility, materials, tags, settings and keys"
        return (f"Keep every setting of the {thing}{more} per variation: the variation shown now gets its own copy of "
                f"their {keys}, so you can change them there without touching Default or the other variations. "
                "Pick a variation other than Default first (Variations tab, next to Attributes)")

    @classmethod
    def poll(cls, context):
        s = context.scene
        if not (hasattr(s, "b4d_variations") and in_use(s) and s.b4d_var_active != DEFAULT):
            cls.poll_message_set("Show a variation other than Default first (Variations tab)")
            return False
        return True

    def execute(self, context):
        scene = context.scene
        idbs = _picked(context, self.what)
        if not idbs:
            return {"CANCELLED"}
        if self.remove:
            keys = keys_of_items(scene, scene.b4d_var_active, idbs)
            if keys:
                remove_change(scene, scene.b4d_var_active, keys)
            return {"FINISHED"}
        n = add_changes(scene, scene.b4d_var_active, [pair for idb in idbs for pair in element_paths(idb)])
        self.report({"INFO"}, f"{n} settings added to {active(scene).name}")
        return {"FINISHED"}


def _om_menu(self, context):
    lay = self.layout
    lay.separator()
    lay.operator("blenda4d.var_items", text="Add to Variation", icon="ADD").what = "OBJECTS"
    lay.operator("blenda4d.var_items", text="Add to Variation with Children", icon="ADD").what = "CHILDREN"
    op = lay.operator("blenda4d.var_items", text="Remove from Variation", icon="X")
    op.what, op.remove = "OBJECTS", True


def _mm_menu(self, context):
    lay = self.layout
    lay.separator()
    lay.operator("blenda4d.var_items", text="Add to Variation", icon="ADD").what = "MATERIAL"
    op = lay.operator("blenda4d.var_items", text="Remove from Variation", icon="X")
    op.what, op.remove = "MATERIAL", True


MENUS = (("BLENDA4D_MT_om_context", _om_menu), ("BLENDA4D_MT_mm_context", _mm_menu))


def managers_drop():
    from . import managers
    return managers.OM_DROP


def drop_objects(context, objs, event):
    """Objects dragged out of the Object Manager and let go over the Variations: every setting of them goes to the
    variation under the pointer, or to the one shown. Returns True when it took the drop."""
    from . import variations_ui as U
    scene = context.scene
    for a in context.window.screen.areas:
        r = next((x for x in a.regions if x.type == "WINDOW"), None)
        if r is None or not U.shows(a) or not (r.x <= event.mouse_x < r.x + r.width and r.y <= event.mouse_y < r.y + r.height):
            continue
        hit = U._at(event.mouse_x - r.x, event.mouse_y - r.y)
        uid = scene.b4d_var_active
        if hit is not None and hit[0] == "row" and 0 <= hit[1] < len(items(scene)):
            uid = items(scene)[hit[1]].uid
        if uid == DEFAULT:
            return True                                # Default keeps everything already
        add_changes(scene, uid, [pair for o in objs for pair in element_paths(o)])
        bpy.ops.ed.undo_push(message="Add to Variation")
        return True
    return False


# --- the Variations tab ----------------------------------------------------------------------------------------------

def describe(key):
    """(item name, setting name, icon) for a change's row."""
    ref, path = split_key(key)
    idb = lookup(ref)
    name = idb.name if idb is not None else "(missing)"
    icon = {"OB": "OBJECT_DATA", "MA": "MATERIAL", "WO": "WORLD", "LA": "LIGHT_DATA", "CA": "CAMERA_DATA",
            "CO": "OUTLINER_COLLECTION", "SC": "SCENE_DATA"}.get(ref.split(":")[0], "DOT")
    if path == TAGS:
        return name, "Materials", icon
    if path == ANIM:
        return name, "Animation", icon
    nice = {"location": "Position", "rotation_euler": "Rotation", "scale": "Scale", "hide_viewport": "Hidden in Viewport",
            "hide_render": "Hidden in Renders", "b4d_vis_editor": "Visible in Editor", "b4d_vis_render": "Visible in Renderer",
            "b4d_enabled": "Enabled", "color": "Color"}
    if path in nice:
        return name, nice[path], icon
    parent_path, last = _split(path)
    label = last.strip('[]"')
    if idb is not None:
        try:
            parent = idb.path_resolve(parent_path) if parent_path else idb
            if last.startswith("[") and parent_path.endswith("]") and isinstance(parent, bpy.types.Modifier):
                ng = getattr(parent, "node_group", None)
                it = next((i for i in ng.interface.items_tree if getattr(i, "identifier", "") == label), None) if ng else None
                label = f"{parent.name} › {it.name if it else label}"
            elif last.startswith("[") and isinstance(parent, bpy.types.bpy_prop_collection):
                owner_node = idb.path_resolve(_split(parent_path)[0])
                sock = parent[int(label)]
                label = f"{owner_node.name} › {sock.name}"
            elif not last.startswith("["):
                p = parent.bl_rna.properties.get(last)
                label = p.name if p is not None and p.name else last
                if parent is not idb and hasattr(parent, "name"):
                    label = f"{parent.name} › {label}"
        except (ValueError, AttributeError, KeyError, TypeError, IndexError):
            pass
    return name, label, icon


VALUE_TEXT = {}         # setting path -> fn(value) giving its text in the change list (layers: a layer's name, not its number)


def value_text(path, v):
    fn = VALUE_TEXT.get(path)
    if fn is not None:
        try:
            return fn(v)
        except Exception:
            pass
    return _value_text(v)


def _value_text(v):
    if isinstance(v, bool):
        return "On" if v else "Off"
    if isinstance(v, float):
        return f"{v:.3g}"
    if isinstance(v, list):
        return ", ".join(f"{x:.3g}" if isinstance(x, float) else str(x) for x in v)
    if isinstance(v, dict):
        if "id" in v:
            idb = lookup(v["id"]) if v["id"] else None
            return idb.name if idb is not None else "None"
        return ", ".join(m.name for m in (lookup(r) for r in v.get("m", [])) if m is not None) or "None"
    return str(v)


def draw(layout, context):
    """The panel's part of the Variations tab: nothing under the tab strip; variations_ui draws the manager there."""
    layout.separator(factor=0.2)


def category(key):
    """Which Record setting covers a change."""
    ref, path = split_key(key)
    if path == ANIM:
        return "ANIMATION"
    if ref.startswith("MA:") or path == TAGS:
        return "MATERIALS"
    if path in ("location", "rotation_euler", "scale"):
        return "TRANSFORM"
    if path in ("hide_viewport", "hide_render", "visible_camera", "b4d_vis_editor", "b4d_vis_render", "b4d_enabled") \
            or path.endswith((".show_viewport", ".show_render")):
        return "VISIBILITY"
    return "SETTINGS"


class BLENDA4D_OT_var_move(bpy.types.Operator):
    bl_idname = "blenda4d.var_move"
    bl_label = "Move Variation"
    bl_description = ("Move Up and Move Down change the order among variations under the same parent. Move Out "
                      "takes it out from under its parent: it then no longer starts with that parent's changes")
    bl_options = {"REGISTER", "UNDO"}
    step: bpy.props.IntProperty(options={"SKIP_SAVE"})

    @classmethod
    def poll(cls, context):
        s = context.scene
        return hasattr(s, "b4d_variations") and 0 < s.b4d_var_index < len(s.b4d_variations)

    def execute(self, context):
        scene = context.scene
        move(scene, items(scene)[scene.b4d_var_index].uid, self.step)
        return {"FINISHED"}


classes = (BLENDA4D_Variation, BLENDA4D_OT_var_switch, BLENDA4D_OT_var_new, BLENDA4D_OT_var_delete,
           BLENDA4D_OT_var_remove_change, BLENDA4D_OT_var_button, BLENDA4D_OT_var_move, BLENDA4D_OT_var_items)
WHAT = (("TRANSFORM", "Position, Rotation, Scale", "Record moving, turning and scaling"),
        ("VISIBILITY", "Visibility", "Record the visibility dots, Enabled and hiding"),
        ("MATERIALS", "Materials", "Record materials, Material tags and material settings"),
        ("SETTINGS", "Other Settings", "Record every other setting of objects, lights, cameras and the world"),
        ("ANIMATION", "Animation", "Record keys: keys made while a variation is shown are its own, and editing keys "
                                   "it inherits gives it its own copy of them"),
        ("CAMERA", "Camera", "Record which camera the scene renders through"),
        ("RENDER", "Render Setting", "Record which render setting is used"))
HANDLERS = ((bpy.app.handlers.depsgraph_update_post, _on_update), (bpy.app.handlers.load_post, _on_load),
            (bpy.app.handlers.undo_post, _on_undo), (bpy.app.handlers.redo_post, _on_undo),
            (bpy.app.handlers.save_pre, _on_save))


def _record_toggled(scene, _context):
    refresh()


def register():
    for c in classes:
        bpy.utils.register_class(c)
    S = bpy.types.Scene
    S.b4d_variations = bpy.props.CollectionProperty(type=BLENDA4D_Variation, description="The scene's variations")
    S.b4d_var_index = bpy.props.IntProperty(name="Selected Variation", default=0, description="The variation picked in the list")
    S.b4d_var_active = bpy.props.IntProperty(default=0, description="The variation the scene shows")
    S.b4d_var_next = bpy.props.IntProperty(default=1)
    S.b4d_var_base = bpy.props.StringProperty(default="{}", description="Default's value of everything a variation changes")
    S.b4d_var_record = bpy.props.BoolProperty(
        name="Record Changes", default=True, update=_record_toggled,
        description="Every edit made while a variation is active becomes one of its changes, like recording keys "
                    "(Auto Keying in Blender). Off: edits change the scene for every variation, and a setting is added "
                    "with a right-click on its field")
    S.b4d_var_what = bpy.props.EnumProperty(
        name="Record", items=WHAT, options={"ENUM_FLAG"}, default={w[0] for w in WHAT},
        description="Which kinds of edits Record Changes keeps")
    bpy.types.WindowManager.b4d_var_link = bpy.props.BoolProperty(
        name="Link Selection", default=False,
        description="Clicking a change selects its object in the Object Manager and the viewport")
    for h, fn in HANDLERS:
        if fn not in h:
            h.append(fn)
    bpy.types.UI_MT_button_context_menu.append(_button_menu)
    for name, fn in MENUS:
        m = getattr(bpy.types, name, None)
        if m is not None:
            m.append(fn)
    if drop_objects not in managers_drop():
        managers_drop().append(drop_objects)
    from . import variations_ui
    variations_ui.register()
    from . import managers
    managers.VARIATIONS_PAGE[:] = [draw]
    refresh()


def unregister():
    from . import variations_ui
    variations_ui.unregister()
    from . import managers
    managers.VARIATIONS_PAGE[:] = []
    bpy.types.UI_MT_button_context_menu.remove(_button_menu)
    for name, fn in MENUS:
        m = getattr(bpy.types, name, None)
        if m is not None:
            try:
                m.remove(fn)
            except ValueError:
                pass
    if drop_objects in managers_drop():
        managers_drop().remove(drop_objects)
    for h, fn in HANDLERS:
        if fn in h:
            h.remove(fn)
    S = bpy.types.Scene
    for n in ("b4d_variations", "b4d_var_index", "b4d_var_active", "b4d_var_next", "b4d_var_base", "b4d_var_record",
              "b4d_var_what"):
        if hasattr(S, n):
            delattr(S, n)
    if hasattr(bpy.types.WindowManager, "b4d_var_link"):
        del bpy.types.WindowManager.b4d_var_link
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
    _snap.clear()
    _ids.clear()
