# SPDX-License-Identifier: GPL-3.0-or-later
"""The last modelling action's settings in the Attribute Manager (GH #16).

After Inset, Bevel, Extrude, Loop Cut, Subdivide and the other mesh commands below, the Attribute Manager shows that
action's settings, as C4D shows a tool's settings there. Each setting is a field of Blenda's own (a copy of the
action's setting); changing it does the action again with the new value, at once, from the field: Blender's own
undo-and-redo (ed.undo_redo, what its hidden Adjust Last Operation panel uses), asked to keep its undo step so the next
change and Undo still find it. The page goes as soon as anything else is done (a selection is an action too)."""
import bpy

# Blender's mesh commands that get the page (bpy.ops.mesh.<name>)
OPS = ("inset", "bevel", "extrude_region_move", "extrude_region_shrink_fatten", "extrude_faces_move",
       "extrude_context_move", "extrude_edges_move", "extrude_vertices_move", "loopcut_slide", "offset_edge_loops_slide",
       "subdivide", "unsubdivide", "spin", "vertices_smooth", "bridge_edge_loops", "poke", "solidify", "wireframe",
       "merge", "remove_doubles", "dissolve_limited", "decimate", "fill_grid", "beautify_fill", "edge_face_add")
MOVE_SHOWN = {"value"}                     # a macro's move or slide step: only how far it goes is a setting
_sync = [False]                            # True while Blenda copies the action's settings into its fields
_seen = {"op": 0}
_classes = []


def _key(idname):
    return idname.lower()                  # MESH_OT_inset -> mesh_ot_inset


def _fields(rna):
    """(prop name in Blenda's copy, step or None, the action's property) for each setting shown."""
    out = []
    for p in rna.properties:
        if p.identifier == "rna_type" or p.is_hidden:
            continue
        if p.type == "POINTER" and p.fixed_type is not None:
            step = p.identifier
            for q in p.fixed_type.properties:
                if q.identifier == "rna_type" or q.is_hidden:
                    continue
                if step.startswith("TRANSFORM_OT_") and q.identifier not in MOVE_SHOWN:
                    continue
                out.append((f"{step}__{q.identifier}", step, q))
        elif p.type in {"BOOLEAN", "INT", "FLOAT", "ENUM"}:
            out.append((p.identifier, None, p))
    return out


def _changed(self, context):
    if not _sync[0]:
        redo(context)


def _prop(p, name):
    """A Blender property like the action's setting p, for Blenda's copy."""
    kw = dict(name=name or p.name, description=p.description, update=_changed)
    arr = getattr(p, "is_array", False) and p.array_length > 0
    if p.type == "BOOLEAN":
        return (bpy.props.BoolVectorProperty(size=p.array_length, **kw) if arr else bpy.props.BoolProperty(default=p.default, **kw))
    if p.type == "INT":
        lim = dict(min=p.hard_min, max=p.hard_max, soft_min=p.soft_min, soft_max=p.soft_max)
        return (bpy.props.IntVectorProperty(size=p.array_length, **lim, **kw) if arr else bpy.props.IntProperty(default=p.default, **lim, **kw))
    if p.type == "FLOAT":
        lim = dict(min=p.hard_min, max=p.hard_max, soft_min=p.soft_min, soft_max=p.soft_max, precision=p.precision, step=int(p.step))
        sub = {}
        for k, v in (("subtype", p.subtype), ("unit", p.unit)):
            sub[k] = v
        for attempt in (sub, {"unit": p.unit}, {}):
            try:
                if arr:
                    return bpy.props.FloatVectorProperty(size=p.array_length, **lim, **attempt, **kw)
                return bpy.props.FloatProperty(default=p.default, **lim, **attempt, **kw)
            except TypeError:
                continue
    if p.type == "ENUM":
        items = [(e.identifier, e.name, e.description, e.value) for e in p.enum_items]
        if not items:
            return None
        if p.is_enum_flag:
            return bpy.props.EnumProperty(items=items, options={"ENUM_FLAG"}, **kw)
        return bpy.props.EnumProperty(items=items, default=p.default if p.default in {i[0] for i in items} else items[0][0], **kw)
    return None


def _op_rna(name):
    try:
        return getattr(bpy.ops.mesh, name).get_rna_type()
    except (AttributeError, KeyError):
        return None


def _op(context):
    if context.mode != "EDIT_MESH":
        return None
    ops = context.window_manager.operators
    if not ops:
        return None
    op = ops[-1]
    holder = getattr(context.window_manager, "b4d_lastop", None)
    if holder is None or not hasattr(holder, _key(op.bl_idname)):
        return None
    return op


def _src(op, step):
    """Where a setting lives: the action itself, or (a two-step action like Extrude) the step's own copy, which is
    what Blender's redo reads."""
    if not step:
        return op.properties
    for m in getattr(op, "macros", ()) or ():
        if m.bl_idname == step:
            return m.properties
    return getattr(op.properties, step, None)


def _copy_in(context, op):
    """The action's settings -> Blenda's fields (no redo while copying)."""
    pg = getattr(context.window_manager.b4d_lastop, _key(op.bl_idname))
    _sync[0] = True
    try:
        for name, step, p in _fields(op.properties.bl_rna):
            src = _src(op, step)
            if src is None:
                continue
            v = getattr(src, p.identifier)
            try:
                setattr(pg, name, tuple(v) if hasattr(v, "__len__") and not isinstance(v, (str, set)) else v)
            except (TypeError, ValueError, AttributeError):
                pass
    finally:
        _sync[0] = False
    _seen["op"] = op.as_pointer()


def _copy_out(context, op):
    """Blenda's fields -> the action's settings."""
    pg = getattr(context.window_manager.b4d_lastop, _key(op.bl_idname))
    for name, step, p in _fields(op.properties.bl_rna):
        dst = _src(op, step)
        if dst is None:
            continue
        try:
            setattr(dst, p.identifier, getattr(pg, name))
        except (TypeError, ValueError, AttributeError):
            pass


def _view3d(window):
    for a in window.screen.areas:
        if a.type == "VIEW_3D":
            r = next((r for r in a.regions if r.type == "WINDOW"), None)
            if r is not None:
                return a, r
    return None, None


def redo(context):
    """Do the last action again with the fields' values."""
    op = _op(context)
    window = context.window
    if op is None or window is None:
        return
    _copy_out(context, op)
    area, region = _view3d(window)
    if area is None:
        return
    with context.temp_override(window=window, area=area, region=region):
        if bpy.ops.ed.undo_redo.poll():
            bpy.ops.ed.undo_redo("EXEC_DEFAULT", True)        # True: the redone action keeps its undo step
    ops = context.window_manager.operators
    if ops:
        _seen["op"] = ops[-1].as_pointer()
    for a in window.screen.areas:
        a.tag_redraw()


def _later_copy_in():
    try:
        for w in bpy.context.window_manager.windows:
            with bpy.context.temp_override(window=w):
                op = _op(bpy.context)
                if op is not None and op.as_pointer() != _seen["op"]:
                    _copy_in(bpy.context, op)
                    for a in w.screen.areas:
                        a.tag_redraw()
    except Exception:
        import traceback
        traceback.print_exc()
    return None


def _name(op):
    try:
        from .modeltools import all_entries
        tool = op.bl_idname.replace("MESH_OT_", "mesh.")
        e = next((e for e in all_entries() if e[1].split(":")[0] == tool or e[2] == "ops." + tool), None)
        if e:
            return e[3]
    except Exception:
        pass
    return op.bl_label


def draw_page(layout, context):
    """The Attribute Manager's page right after a modelling action: its settings. False when there is none."""
    op = _op(context)
    if op is None:
        return False
    if op.as_pointer() != _seen["op"] and not bpy.app.timers.is_registered(_later_copy_in):
        bpy.app.timers.register(_later_copy_in, first_interval=0.0)   # a draw may not write: copy right after it
    pg = getattr(context.window_manager.b4d_lastop, _key(op.bl_idname))
    layout.label(text=f"Tool [{_name(op)}]", icon="TOOL_SETTINGS")
    layout.label(text="Options")
    col = layout.column()
    col.use_property_split = True
    col.use_property_decorate = False
    col.enabled = op.as_pointer() == _seen["op"]
    for name, step, p in _fields(op.properties.bl_rna):
        text = "Offset" if step and step.startswith("TRANSFORM_OT_") and p.identifier == "value" else None
        if text:
            col.prop(pg, name, text=text)
        else:
            col.prop(pg, name)
    return True


def register():
    holder_ann = {}
    for name in OPS:
        rna = _op_rna(name)
        if rna is None:
            continue
        ann = {}
        for fname, step, p in _fields(rna):
            prop = _prop(p, None)
            if prop is not None:
                ann[fname] = prop
        cls = type(f"B4D_PG_last_{name}", (bpy.types.PropertyGroup,), {"__annotations__": ann})
        bpy.utils.register_class(cls)
        _classes.append(cls)
        holder_ann[_key(rna.identifier)] = bpy.props.PointerProperty(type=cls)
    holder = type("B4D_PG_lastop", (bpy.types.PropertyGroup,), {"__annotations__": holder_ann})
    bpy.utils.register_class(holder)
    _classes.append(holder)
    bpy.types.WindowManager.b4d_lastop = bpy.props.PointerProperty(type=holder)


def unregister():
    if hasattr(bpy.types.WindowManager, "b4d_lastop"):
        del bpy.types.WindowManager.b4d_lastop
    for cls in reversed(_classes):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
    _classes.clear()
    _seen["op"] = 0
