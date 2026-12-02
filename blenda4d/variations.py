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
MISSING = object()
KINDS = {"OB": "objects", "LA": "lights", "CA": "cameras", "CU": "curves", "MA": "materials", "WO": "worlds",
         "CO": "collections", "SC": "scenes", "IM": "images", "NT": "node_groups"}
WATCHED = ("OB", "LA", "CA", "CU", "MA", "WO", "CO", "SC")      # what Record Changes looks at
OBJECT_PROPS = ("location", "rotation_euler", "scale", "hide_viewport", "hide_render", "visible_camera", "color")
SCENE_PROPS = ("frame_start", "frame_end", "world")
# the Attribute Manager's fields that show a Blender setting another way: a change is kept on the setting itself
SHOWN_AS = {"b4d_pos": "location", "b4d_rot": "rotation_euler", "b4d_scale": "scale", "b4d_size": "scale"}
SKIP = {"name", "name_full", "users", "use_fake_user", "use_extra_user", "is_evaluated", "original", "session_uid",
        "is_missing", "is_runtime_data", "is_editmode", "tag", "is_library_indirect", "library_weak_reference",
        "show_expanded", "is_active", "is_override_data", "rna_type", "b4d_om_closed", "b4d_trace_index",
        "b4d_vor_source_index", "b4d_pos", "b4d_rot", "b4d_scale", "b4d_size", "wired"}

_snap = {}                     # item pointer -> {path: value}: what the scene held at the last look
_quiet = [False]               # our own writes are not edits
_seen = {"camera": None, "render": None}
_ids = {}                      # "OB:uid" -> item, rebuilt when an item goes missing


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
         "CO": "Collection", "SC": "Scene", "IM": "Image", "NT": "NodeTree"}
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
        if ident in SKIP or ident.startswith("is_") or (own_only and not ident.startswith("b4d_")):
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
        if k == UID or k.startswith(("_", "b4d_tag_", "b4d_type", "b4d_var")) or k == "cycles":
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
    elif isinstance(idb, (bpy.types.Material, bpy.types.World)):
        _custom(idb, out)
        if idb.node_tree is not None:
            for n in idb.node_tree.nodes:
                pre = 'node_tree.nodes["%s"].' % _esc(n.name)
                _simple(n, pre, out, 1)
                for i, s in enumerate(n.inputs):
                    if not s.is_linked and hasattr(s, "default_value"):
                        out.append(pre + "inputs[%d].default_value" % i)
        if isinstance(idb, bpy.types.Material):
            out.append("diffuse_color")
    elif isinstance(idb, bpy.types.Collection):
        out.extend(("hide_viewport", "hide_render", "hide_select"))
    elif isinstance(idb, bpy.types.Scene):
        out.extend(SCENE_PROPS)
    else:
        _simple(idb, "", out, 1)
        _custom(idb, out)
    return out


def animated(idb):
    """Paths with keys or drivers."""
    ad = getattr(idb, "animation_data", None)
    if ad is None:
        return set()
    out = {d.data_path for d in ad.drivers}
    act = ad.action
    if act is not None:
        try:
            for layer in act.layers:
                for strip in layer.strips:
                    for slot in act.slots:
                        bag = strip.channelbag(slot)
                        if bag is not None:
                            out.update(fc.data_path for fc in bag.fcurves)
        except AttributeError:
            out.update(fc.data_path for fc in getattr(act, "fcurves", ()))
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
    b = base(scene)
    if any(k not in used for k in b):
        _put_base(scene, {k: x for k, x in b.items() if k in used})


def add_change(scene, uid, idb, path):
    """Make `path` of `idb` a change of variation `uid`, keeping the value that variation shows now."""
    v = find(scene, uid)
    path = SHOWN_AS.get(path, path)
    key = make_key(idb, path) if v is not None and uid != DEFAULT else None
    if key is None or path in animated(idb):
        return False
    live = read(idb, path)
    if live is MISSING:
        return False
    capture(scene)
    allc, b = _all(scene), base(scene)
    if key not in b:
        b[key] = live
        _put_base(scene, b)
    allc[uid][key] = live if scene.b4d_var_active == uid else value_for(scene, uid, key, allc, b)
    _put(v, allc[uid])
    refresh()
    redraw()
    return True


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
    _next[0] = 0
    scene = bpy.context.scene
    if scene is None or not hasattr(scene, "b4d_variations") or not recording(scene):
        return
    for k in WATCHED:
        for idb in getattr(bpy.data, KINDS[k]):
            _snap[idb.as_pointer()] = snapshot(idb)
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
    changed = False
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
                      "switching to another variation shows that one's value")
    bl_options = {"REGISTER", "UNDO"}
    remove: bpy.props.BoolProperty(options={"SKIP_SAVE"})

    @classmethod
    def description(cls, context, props):
        if props.remove:
            return ("Stop keeping this setting per variation: the variation shown now gives up its own value, and the "
                    "value of the variation above it (or Default's) shows again")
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
        if self.remove:
            remove_change(scene, scene.b4d_var_active, [make_key(idb, path)])
        elif not add_change(scene, scene.b4d_var_active, idb, path):
            self.report({"INFO"}, "This setting cannot change per variation (it may be animated)")
            return {"CANCELLED"}
        return {"FINISHED"}


def _button_menu(self, context):
    s = context.scene
    if not hasattr(s, "b4d_variations") or not in_use(s) or s.b4d_var_active == DEFAULT:
        return
    hit = keys_of_button(context)
    if hit is None:
        return
    key = make_key(hit[0], hit[1])
    owned = key in changes(active(s))
    self.layout.separator()
    if owned:
        op = self.layout.operator("blenda4d.var_button", text="Remove from Variation", icon="X")
        op.remove = True
    else:
        self.layout.operator("blenda4d.var_button", text="Add to Variation", icon="ADD")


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
           BLENDA4D_OT_var_remove_change, BLENDA4D_OT_var_button, BLENDA4D_OT_var_move)
WHAT = (("TRANSFORM", "Position, Rotation, Scale", "Record moving, turning and scaling"),
        ("VISIBILITY", "Visibility", "Record the visibility dots, Enabled and hiding"),
        ("MATERIALS", "Materials", "Record materials, Material tags and material settings"),
        ("SETTINGS", "Other Settings", "Record every other setting of objects, lights, cameras and the world"),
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
