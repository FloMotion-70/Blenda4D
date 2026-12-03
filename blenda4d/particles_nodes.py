# SPDX-License-Identifier: GPL-3.0-or-later
"""The nodes of a Particle Group: one Geometry Nodes simulation that every emitter, force and mapper feeds.

Each simulated step runs the group's stages in Object Manager order (an emitter adds particles, a force changes their
velocity, a mapper changes their colour), then moves every particle by its velocity, ages it and removes the ones past
their lifetime. Particles are points of a point cloud carrying:
  velocity (vector, m/s), Color (RGBA), radius (m), age and lifetime (seconds, lifetime 0 = forever), id (int).
Settings live on the emitter, force and mapper objects (Blender properties, so they can be keyed) and reach the nodes
through drivers on Value nodes; only adding, removing or reordering stages, or changing a mode, builds the nodes again.

The step is split into separate functions (emit, forces, mappers, integrate) that only read and write those
attributes, so another back end (a GPU viewport preview) could run the same stages later."""
import math

import bpy

# Blender's own axes: an emitter fires along its local +Y (the shown Z axis), its shape lies in its local XZ plane.
AXIS = (0.0, 1.0, 0.0)


class B:
    """A node tree under construction, with small helpers that take sockets or plain numbers."""

    def __init__(self, tree, scene):
        self.t, self.n, self.l, self.scene = tree, tree.nodes, tree.links, scene
        self.needs = set()
        self.push = []          # [(mesh of loose vertices with b4d_push, [body names])] from Collide stages

    def new(self, typ, **attrs):
        node = self.n.new(typ)
        for k, v in attrs.items():
            setattr(node, k, v)
        return node

    def put(self, sock, value):
        if hasattr(value, "is_output"):
            self.l.new(value, sock)
        else:
            sock.default_value = value

    def math(self, op, a, b=None, c=None):
        m = self.new("ShaderNodeMath", operation=op)
        self.put(m.inputs[0], a)
        if b is not None:
            self.put(m.inputs[1], b)
        if c is not None:
            self.put(m.inputs[2], c)
        return m.outputs[0]

    def vmath(self, op, a, b=None, scale=None, c=None):
        m = self.new("ShaderNodeVectorMath", operation=op)
        self.put(m.inputs[0], a)
        if b is not None:
            self.put(m.inputs[1], b)
        if c is not None:
            self.put(m.inputs[2], c)
        if scale is not None:
            self.put(m.inputs["Scale"], scale)
        return m.outputs["Value" if op in ("LENGTH", "DOT_PRODUCT", "DISTANCE") else "Vector"]

    def imath(self, op, a, b=None):
        m = self.new("FunctionNodeIntegerMath", operation=op)
        self.put(m.inputs[0], a)
        if b is not None:
            self.put(m.inputs[1], b)
        return m.outputs[0]

    def xyz(self, x, y, z):
        c = self.new("ShaderNodeCombineXYZ")
        for i, v in enumerate((x, y, z)):
            self.put(c.inputs[i], v)
        return c.outputs[0]

    def driven(self, owner, path, expr="var", extra=()):
        """A Value node driven by owner.path; extra: (name, id, path) variables (an id may be a Scene)."""
        node = self.new("ShaderNodeValue")
        d = node.outputs[0].driver_add("default_value").driver
        d.type = "SCRIPTED"
        v = d.variables.new(); v.name = "var"; v.type = "SINGLE_PROP"
        v.targets[0].id = owner
        v.targets[0].data_path = path
        for name, ident, p in extra:
            w = d.variables.new(); w.name = name; w.type = "SINGLE_PROP"
            if isinstance(ident, bpy.types.Scene):
                w.targets[0].id_type = "SCENE"
            w.targets[0].id = ident
            w.targets[0].data_path = p
        d.expression = expr
        return node.outputs[0]

    def fps(self):
        return ("fps", self.scene, "render.fps")

    def attr(self, name, typ):
        a = self.new("GeometryNodeInputNamedAttribute", data_type=typ)
        a.inputs["Name"].default_value = name
        return a.outputs["Attribute"]

    def store(self, geo, name, typ, value, selection=None):
        st = self.new("GeometryNodeStoreNamedAttribute", data_type=typ, domain="POINT")
        self.l.new(geo, st.inputs["Geometry"])
        st.inputs["Name"].default_value = name
        self.put(st.inputs["Value"], value)
        if selection is not None:
            self.put(st.inputs["Selection"], selection)
        return st.outputs["Geometry"]

    def rand(self, ident, seed, salt):
        """A random float in 0..1 for each particle, from its id, the stage's seed and a salt."""
        r = self.new("FunctionNodeRandomValue", data_type="FLOAT")
        self.put(r.inputs["ID"], ident)
        self.put(r.inputs["Seed"], self.math("ADD", seed, float(salt)))
        return r.outputs["Value"]

    def spread(self, base, u, amount):
        """base + amount * (u - 0.5): the variance is a spread in the value's own units, half each way (a speed of 100
        with a variance of 50 gives 75 to 125), never below 0."""
        return self.math("MAXIMUM", self.math("MULTIPLY_ADD", self.math("SUBTRACT", u, 0.5), amount, base), 0.0)

    def object_info(self, ob):
        oi = self.new("GeometryNodeObjectInfo", transform_space="RELATIVE")
        oi.inputs["Object"].default_value = ob
        return oi


# --- emitter -----------------------------------------------------------------------------------------------------

def _count(b, e, dt):
    """How many particles the emitter makes this step."""
    t = b.new("GeometryNodeInputSceneTime")
    frame, sec = t.outputs["Frame"], t.outputs["Seconds"]
    start = b.driven(e, "b4d_pe_start")
    mode = e.b4d_pe_mode
    if mode == "SHOT":
        hit = b.math("COMPARE", frame, start, 0.5)
        return b.math("MULTIPLY", hit, b.driven(e, "b4d_pe_count"))
    if mode == "PULSE":
        since = b.math("SUBTRACT", frame, start)
        every = b.math("MAXIMUM", b.driven(e, "b4d_pe_interval"), 1.0)
        on = b.math("MULTIPLY", b.math("COMPARE", b.math("FLOORED_MODULO", b.math("ROUND", since), every), 0.0, 0.5),
                    b.math("GREATER_THAN", since, -0.5))
        return b.math("MULTIPLY", on, b.driven(e, "b4d_pe_count"))
    # Constant: rate per second, counted from the start so fractions carry over from step to step
    start_sec = b.driven(e, "b4d_pe_start", "var / fps", (b.fps(),))
    stop = b.driven(e, "b4d_pe_stop")
    rate = b.driven(e, "b4d_pe_rate", "var * fps" if e.b4d_pe_per == "FRAME" else "var", (b.fps(),))
    now = b.math("SUBTRACT", sec, start_sec)
    before = b.math("SUBTRACT", now, dt)
    n = b.math("SUBTRACT", b.math("FLOOR", b.math("MULTIPLY", rate, b.math("MAXIMUM", now, 0.0))),
               b.math("FLOOR", b.math("MULTIPLY", rate, b.math("MAXIMUM", before, 0.0))))
    running = b.math("MAXIMUM", b.math("LESS_THAN", stop, 0.5), b.math("LESS_THAN", frame, b.math("ADD", stop, 0.5)))
    return b.math("MULTIPLY", n, running)


def _shape_point(b, e, ident, seed):
    """Where on the emitter's shape a particle is born, in the emitter's own space."""
    shape = e.b4d_pe_shape
    u, v, w = (b.rand(ident, seed, s) for s in (11, 12, 13))
    sx = b.driven(e, "b4d_pe_size[0]", "var * 0.01")
    sy = b.driven(e, "b4d_pe_size[1]", "var * 0.01")           # shown Y: Blender Z
    sz = b.driven(e, "b4d_pe_size[2]", "var * 0.01")           # shown Z: Blender Y, along the emission
    if shape == "RECTANGLE":
        return b.xyz(b.math("MULTIPLY", b.math("SUBTRACT", u, 0.5), sx), 0.0, b.math("MULTIPLY", b.math("SUBTRACT", v, 0.5), sy))
    if shape == "CUBE":
        return b.xyz(b.math("MULTIPLY", b.math("SUBTRACT", u, 0.5), sx), b.math("MULTIPLY", b.math("SUBTRACT", w, 0.5), sz),
                     b.math("MULTIPLY", b.math("SUBTRACT", v, 0.5), sy))
    rad = b.driven(e, "b4d_pe_radius", "var * 0.01")
    if shape == "CIRCLE":
        r = b.math("MULTIPLY", b.math("SQRT", u), rad)
        a = b.math("MULTIPLY", v, 2 * math.pi)
        return b.xyz(b.math("MULTIPLY", r, b.math("COSINE", a)), 0.0, b.math("MULTIPLY", r, b.math("SINE", a)))
    if shape == "SPHERE":
        r = b.math("MULTIPLY", b.math("POWER", u, 1.0 / 3.0), rad)
        return b.vmath("SCALE", _unit(b, v, w), scale=r)
    return b.xyz(0.0, 0.0, 0.0)                  # Point


def _unit(b, u, v):
    """An even random direction from two random numbers."""
    z = b.math("MULTIPLY_ADD", u, 2.0, -1.0)
    s = b.math("SQRT", b.math("MAXIMUM", b.math("SUBTRACT", 1.0, b.math("MULTIPLY", z, z)), 0.0))
    a = b.math("MULTIPLY", v, 2 * math.pi)
    return b.xyz(b.math("MULTIPLY", s, b.math("COSINE", a)), b.math("MULTIPLY", s, b.math("SINE", a)), z)


def _direction(b, e, ident, seed, local_pos):
    mode = e.b4d_pe_direction
    u, v = b.rand(ident, seed, 21), b.rand(ident, seed, 22)
    if mode == "RANDOM":
        return _unit(b, u, v)
    if mode == "RADIAL":
        return b.vmath("NORMALIZE", b.vmath("ADD", local_pos, b.vmath("SCALE", _unit(b, u, v), scale=1e-5)))
    # Axis: along +Y, spread inside a cone of the Spread angle
    cos_max = b.driven(e, "b4d_pe_spread", "cos(var / 2)")
    c = b.math("SUBTRACT", 1.0, b.math("MULTIPLY", u, b.math("SUBTRACT", 1.0, cos_max)))
    s = b.math("SQRT", b.math("MAXIMUM", b.math("SUBTRACT", 1.0, b.math("MULTIPLY", c, c)), 0.0))
    a = b.math("MULTIPLY", v, 2 * math.pi)
    return b.xyz(b.math("MULTIPLY", s, b.math("COSINE", a)), c, b.math("MULTIPLY", s, b.math("SINE", a)))


def _mesh_points(b, e, count, seed):
    """Up to count points on the Mesh Emitter's object (its Surface, its Points or inside its Volume), each with the
    direction it leaves in stored as "_n": the surface normal (a random direction inside a volume)."""
    src = b.object_info(e.b4d_pe_object).outputs["Geometry"]
    frame = b.new("GeometryNodeInputSceneTime").outputs["Frame"]
    step_seed = b.math("ADD", b.math("MULTIPLY", frame, 7919.0), b.math("MULTIPLY", seed, 104729.0))   # new spots each frame
    idx = b.new("GeometryNodeInputIndex").outputs[0]
    how = e.b4d_pe_source
    sel, wmap = _restriction(b, e), _weight(b, e)
    if how == "POINTS":
        if sel is not None or wmap is not None:                         # only the chosen points (and none weighing 0)
            keep = sel if sel is not None else True
            if wmap is not None:
                keep = b.math("MULTIPLY", keep if sel is not None else 1.0, b.math("GREATER_THAN", wmap, 0.0))
            dg = b.new("GeometryNodeDeleteGeometry", domain="POINT")
            b.l.new(src, dg.inputs["Geometry"]); b.put(dg.inputs["Selection"], b.math("LESS_THAN", keep, 0.5))
            src = dg.outputs[0]
        pts = b.new("GeometryNodePoints")
        b.put(pts.inputs["Count"], count)
        ds = b.new("GeometryNodeAttributeDomainSize", component="MESH")
        b.l.new(src, ds.inputs["Geometry"])
        vi = b.math("MINIMUM", b.math("FLOOR", b.math("MULTIPLY", b.rand(idx, step_seed, 71), ds.outputs["Point Count"])),
                    b.math("SUBTRACT", ds.outputs["Point Count"], 1.0))

        def on_vertex(field):
            si = b.new("GeometryNodeSampleIndex", data_type="FLOAT_VECTOR", domain="POINT")
            b.l.new(src, si.inputs["Geometry"]); b.put(si.inputs["Value"], field); b.put(si.inputs["Index"], vi)
            return si.outputs[0]
        b.put(pts.inputs["Position"], on_vertex(b.new("GeometryNodeInputPosition").outputs[0]))
        out = b.store(pts.outputs[0], "_n", "FLOAT_VECTOR", on_vertex(b.new("GeometryNodeInputNormal").outputs["Normal"]))
        if wmap is not None:                                            # a point weighing 0.3 keeps 3 in 10 of its particles
            si = b.new("GeometryNodeSampleIndex", data_type="FLOAT", domain="POINT")
            b.l.new(src, si.inputs["Geometry"]); b.put(si.inputs["Value"], wmap); b.put(si.inputs["Index"], vi)
            thin = b.new("GeometryNodeDeleteGeometry", domain="POINT")
            b.l.new(out, thin.inputs["Geometry"])
            b.put(thin.inputs["Selection"], b.math("GREATER_THAN", b.rand(idx, step_seed, 72), si.outputs[0]))
            out = thin.outputs[0]
        return out
    if how == "VOLUME":
        m2v = b.new("GeometryNodeMeshToVolume")
        b.l.new(src, m2v.inputs["Mesh"])
        bb = b.new("GeometryNodeBoundBox")
        b.l.new(src, bb.inputs["Geometry"])
        ext = b.vmath("SUBTRACT", bb.outputs["Max"], bb.outputs["Min"])
        sep = b.new("ShaderNodeSeparateXYZ"); b.put(sep.inputs[0], ext)
        box = b.math("MAXIMUM", b.math("MULTIPLY", b.math("MULTIPLY", sep.outputs[0], sep.outputs[1]), sep.outputs[2]), 1e-9)
        dv = b.new("GeometryNodeDistributePointsInVolume")
        b.l.new(m2v.outputs[0], dv.inputs["Volume"])
        b.put(dv.inputs["Density"], b.math("DIVIDE", b.math("MULTIPLY_ADD", count, 3.0, 8.0), box))   # (a box holds more)
        b.put(dv.inputs["Seed"], step_seed)
        pts = b.store(dv.outputs[0], "_n", "FLOAT_VECTOR", _unit(b, b.rand(idx, step_seed, 74), b.rand(idx, step_seed, 75)))
    else:                                                                   # Surface: evenly by area
        area = b.new("GeometryNodeInputMeshFaceArea").outputs[0]
        st = b.new("GeometryNodeAttributeStatistic", data_type="FLOAT", domain="FACE")
        b.l.new(src, st.inputs["Geometry"])
        b.put(st.inputs["Attribute"], area if wmap is None else b.math("MULTIPLY", area, wmap))    # the area that emits
        dp = b.new("GeometryNodeDistributePointsOnFaces", distribute_method="RANDOM")
        b.l.new(src, dp.inputs["Mesh"])
        if sel is not None:
            b.put(st.inputs["Selection"], sel)
            b.put(dp.inputs["Selection"], sel)
        dens = b.math("DIVIDE", b.math("MULTIPLY_ADD", count, 1.3, 8.0), b.math("MAXIMUM", st.outputs["Sum"], 1e-9))
        b.put(dp.inputs["Density"], dens if wmap is None else b.math("MULTIPLY", dens, wmap))
        b.put(dp.inputs["Seed"], step_seed)
        pts = b.store(dp.outputs["Points"], "_n", "FLOAT_VECTOR", dp.outputs["Normal"])
    # a few more were made than asked for: shuffle them and keep count (spots in face order would favour the first faces)
    sort = b.new("GeometryNodeSortElements", domain="POINT")
    b.l.new(pts, sort.inputs["Geometry"]); b.put(sort.inputs["Sort Weight"], b.rand(idx, step_seed, 73))
    trim = b.new("GeometryNodeDeleteGeometry", domain="POINT")
    b.l.new(sort.outputs[0], trim.inputs["Geometry"]); b.put(trim.inputs["Selection"], b.math("GREATER_THAN", idx, b.math("SUBTRACT", count, 0.5)))
    return trim.outputs[0]


def _restriction(b, e):
    """The Mesh Emitter's Restriction (a Point or Polygon Selection: a true/false attribute) as a field, or None."""
    name = getattr(e, "b4d_pe_restrict", "")
    if not name or e.b4d_pe_source == "VOLUME":
        return None
    return b.attr(name, "BOOLEAN")


def _weight(b, e):
    """The Mesh Emitter's Vertex Map (a vertex group: 0 emits nothing, 1 emits fully) as a field, or None."""
    name = getattr(e, "b4d_pe_map", "")
    if not name or e.b4d_pe_source == "VOLUME":
        return None
    return b.attr(name, "FLOAT")


def _spline_points(b, e, count, seed, ident):
    """count points on the Spline Emitter's spline (at its points, or along it at random or every Interval), each
    with the way it leaves stored as "_n": along the spline, outward from it, or any way."""
    src = b.object_info(e.b4d_pe_spline).outputs["Geometry"]
    frame = b.new("GeometryNodeInputSceneTime").outputs["Frame"]
    step_seed = b.math("ADD", b.math("MULTIPLY", frame, 7919.0), b.math("MULTIPLY", seed, 104729.0))
    idx = b.new("GeometryNodeInputIndex").outputs[0]
    pts = b.new("GeometryNodePoints")
    b.put(pts.inputs["Count"], count)
    if e.b4d_pe_ssource == "POINTS":                                    # its points, the intermediate ones too
        c2p = b.new("GeometryNodeCurveToPoints", mode="EVALUATED")
        b.l.new(src, c2p.inputs["Curve"])
        on = b.store(c2p.outputs["Points"], "_t", "FLOAT_VECTOR", c2p.outputs["Tangent"])
        on = b.store(on, "_nm", "FLOAT_VECTOR", c2p.outputs["Normal"])
        ds = b.new("GeometryNodeAttributeDomainSize", component="POINTCLOUD")
        b.l.new(on, ds.inputs["Geometry"])
        n = ds.outputs["Point Count"]
        vi = b.math("MINIMUM", b.math("FLOOR", b.math("MULTIPLY", b.rand(idx, step_seed, 81), n)), b.math("SUBTRACT", n, 1.0))

        def at(field):
            si = b.new("GeometryNodeSampleIndex", data_type="FLOAT_VECTOR", domain="POINT")
            b.l.new(on, si.inputs["Geometry"]); b.put(si.inputs["Value"], field); b.put(si.inputs["Index"], vi)
            return si.outputs[0]
        pos = at(b.new("GeometryNodeInputPosition").outputs[0])
        tan, nrm = at(b.attr("_t", "FLOAT_VECTOR")), at(b.attr("_nm", "FLOAT_VECTOR"))
    else:                                                               # Along: by length over all its segments
        cl = b.new("GeometryNodeCurveLength")
        b.l.new(src, cl.inputs["Curve"])
        total = cl.outputs["Length"]
        if e.b4d_pe_sdist == "INTERVAL":                                # every Interval, taking turns along the spline
            iv = b.math("MAXIMUM", b.driven(e, "b4d_pe_sinterval", "var * 0.01"), 1e-4)
            spots = b.math("ADD", b.math("FLOOR", b.math("DIVIDE", total, iv)), 1.0)
            length = b.math("MULTIPLY", b.math("FLOORED_MODULO", ident, spots), iv)
        else:
            length = b.math("MULTIPLY", b.rand(idx, step_seed, 81), total)
        sc = b.new("GeometryNodeSampleCurve", mode="LENGTH", use_all_curves=True)
        b.l.new(src, sc.inputs["Curves"])
        b.put(sc.inputs["Length"], b.math("MINIMUM", length, total))
        pos, tan, nrm = sc.outputs["Position"], sc.outputs["Tangent"], sc.outputs["Normal"]
    # Thickness: off the spline, any way round it
    a = b.math("MULTIPLY", b.rand(idx, step_seed, 82), 2 * math.pi)
    side = b.vmath("NORMALIZE", b.vmath("ADD", b.vmath("SCALE", nrm, scale=b.math("COSINE", a)),
                                        b.vmath("SCALE", b.vmath("CROSS_PRODUCT", tan, nrm), scale=b.math("SINE", a))))
    thick = b.spread(b.driven(e, "b4d_pe_thick", "var * 0.01"), b.rand(idx, step_seed, 83), b.driven(e, "b4d_pe_thick_var", "var * 0.01"))
    b.put(pts.inputs["Position"], b.vmath("ADD", pos, b.vmath("SCALE", side, scale=thick)))
    return b.store(pts.outputs["Points"], "_n", "FLOAT_VECTOR", tan if e.b4d_pe_sdir == "TANGENT" else side)


def _normal_cone(b, e, ident, seed, normal):
    """Mesh and Spline Emitter: along each spot's direction, spread inside a cone of the Spread angle (or any way)."""
    u, v = b.rand(ident, seed, 21), b.rand(ident, seed, 22)
    if (e.b4d_pe_sdir if e.get("b4d_type") == "pt_splineemitter" else e.b4d_pe_mdir) == "RANDOM":
        return _unit(b, u, v)
    cos_max = b.driven(e, "b4d_pe_spread", "cos(var / 2)")
    c = b.math("SUBTRACT", 1.0, b.math("MULTIPLY", u, b.math("SUBTRACT", 1.0, cos_max)))
    sn = b.math("SQRT", b.math("MAXIMUM", b.math("SUBTRACT", 1.0, b.math("MULTIPLY", c, c)), 0.0))
    a = b.math("MULTIPLY", v, 2 * math.pi)
    cone = b.xyz(b.math("MULTIPLY", sn, b.math("COSINE", a)), c, b.math("MULTIPLY", sn, b.math("SINE", a)))
    al = b.new("FunctionNodeAlignRotationToVector", axis="Y")
    b.put(al.inputs["Vector"], normal)
    rv = b.new("FunctionNodeRotateVector")
    b.put(rv.inputs["Vector"], cone); b.put(rv.inputs["Rotation"], al.outputs[0])
    return rv.outputs[0]


def emit(b, geo, next_id, e, dt):
    """geo + the particles emitter e makes this step; returns (geo, next_id)."""
    count = _count(b, e, dt)
    idx = b.new("GeometryNodeInputIndex").outputs[0]
    ident = b.imath("ADD", next_id, idx)
    seed = b.driven(e, "b4d_pe_seed")
    k = e.get("b4d_type")
    if k in ("pt_meshemitter", "pt_splineemitter"):
        src = e.b4d_pe_object if k == "pt_meshemitter" else e.b4d_pe_spline
        if src is None or src.type != ("MESH" if k == "pt_meshemitter" else "CURVE"):
            return geo, next_id                                       # nothing to emit from yet
        new = _mesh_points(b, e, count, seed) if k == "pt_meshemitter" else _spline_points(b, e, count, seed, ident)
        made = b.new("GeometryNodeAttributeDomainSize", component="POINTCLOUD")
        b.l.new(new, made.inputs["Geometry"])
        made = made.outputs["Point Count"]
        direction = _normal_cone(b, e, ident, seed, b.attr("_n", "FLOAT_VECTOR"))
    else:
        pts = b.new("GeometryNodePoints")
        b.put(pts.inputs["Count"], count)
        oi = b.object_info(e)
        local = _shape_point(b, e, ident, seed)
        tp = b.new("FunctionNodeTransformPoint")
        b.put(tp.inputs["Vector"], local); b.put(tp.inputs["Transform"], oi.outputs["Transform"])
        b.put(pts.inputs["Position"], tp.outputs[0])
        td = b.new("FunctionNodeTransformDirection")
        b.put(td.inputs["Direction"], _direction(b, e, ident, seed, local)); b.put(td.inputs["Transform"], oi.outputs["Transform"])
        direction = td.outputs[0]
        new, made = pts.outputs["Points"], b.math("ROUND", count)
    speed = b.spread(b.driven(e, "b4d_pe_speed", "var * 0.01"), b.rand(ident, seed, 31), b.driven(e, "b4d_pe_speed_var", "var * 0.01"))
    vel = b.vmath("SCALE", b.vmath("NORMALIZE", direction), scale=speed)
    base_life = b.driven(e, "b4d_pe_life", "var / fps", (b.fps(),))
    life = b.math("MULTIPLY", b.spread(base_life, b.rand(ident, seed, 41), b.driven(e, "b4d_pe_life_var", "var / fps", (b.fps(),))),
                  b.math("GREATER_THAN", base_life, 0.0))             # a lifetime of 0 stays 0: forever
    rad = b.spread(b.driven(e, "b4d_pe_pradius", "var * 0.01"), b.rand(ident, seed, 51), b.driven(e, "b4d_pe_pradius_var", "var * 0.01"))
    if e.b4d_pe_color_mode == "RANDOM":
        col = b.new("FunctionNodeCombineColor")
        for i, ch in enumerate(("Red", "Green", "Blue")):
            b.put(col.inputs[ch], b.rand(ident, seed, 61 + i))
        color = col.outputs[0]
    else:
        col = b.new("FunctionNodeCombineColor")
        for i, ch in enumerate(("Red", "Green", "Blue")):
            b.put(col.inputs[ch], b.driven(e, f"b4d_pe_color[{i}]"))
        color = col.outputs[0]
    new = b.store(new, "velocity", "FLOAT_VECTOR", vel)
    new = b.store(new, "Color", "FLOAT_COLOR", color)
    new = b.store(new, "radius", "FLOAT", rad)
    if "birth_radius" in b.needs:
        new = b.store(new, "birth_radius", "FLOAT", rad)
    if "rotation" in b.needs:                    # born unturned (a missing rotation reads as zero, which never turns)
        st = b.new("GeometryNodeStoreNamedAttribute", data_type="QUATERNION", domain="POINT")
        b.l.new(new, st.inputs["Geometry"]); st.inputs["Name"].default_value = "rotation"
        new = st.outputs["Geometry"]
    new = b.store(new, "lifetime", "FLOAT", life)
    new = b.store(new, "age", "FLOAT", 0.0)
    new = b.store(new, "id", "INT", ident)
    if k in ("pt_meshemitter", "pt_splineemitter"):
        rm = b.new("GeometryNodeRemoveAttribute")                # its leaving direction is used up
        b.l.new(new, rm.inputs["Geometry"]); rm.inputs["Name"].default_value = "_n"
        new = rm.outputs[0]
    join = b.new("GeometryNodeJoinGeometry")
    b.l.new(new, join.inputs[0])                  # a multi-input lists the last link first: the old particles stay first
    b.l.new(geo, join.inputs[0])
    return join.outputs[0], b.imath("ADD", next_id, made)


# --- forces ------------------------------------------------------------------------------------------------------

def _fields(b, f):
    """How strongly force f works on each particle: its Fields list (the strongest field wins), or None (fully,
    everywhere) with no fields."""
    from . import moclone_fx
    return moclone_fx.falloff(b.n, b.l, f)


def _push(b, geo, accel, dt, f=None):
    """velocity += accel * dt (times the force's fields)"""
    w = _fields(b, f) if f is not None else None
    if w is not None:
        accel = b.vmath("SCALE", accel, scale=w)
    v = b.vmath("ADD", b.attr("velocity", "FLOAT_VECTOR"), b.vmath("SCALE", accel, scale=dt))
    return b.store(geo, "velocity", "FLOAT_VECTOR", v)


def _axis(b, f, local):
    """The force object's local direction (Blender axes) in the group's space, unit length."""
    td = b.new("FunctionNodeTransformDirection")
    b.put(td.inputs["Direction"], local); b.put(td.inputs["Transform"], b.object_info(f).outputs["Transform"])
    return b.vmath("NORMALIZE", td.outputs[0])


def _centre(b, f):
    tp = b.new("FunctionNodeTransformPoint")
    b.put(tp.inputs["Vector"], (0.0, 0.0, 0.0)); b.put(tp.inputs["Transform"], b.object_info(f).outputs["Transform"])
    return tp.outputs[0]


def gravity(b, geo, f, dt):
    acc = b.vmath("SCALE", _axis(b, f, (0.0, 0.0, -1.0)), scale=b.driven(f, "b4d_pf_accel", "var * 0.01"))
    return _push(b, geo, acc, dt, f)


def wind(b, geo, f, dt):
    """Particles take on the wind's speed along its Z axis (shown), Response % of the difference each second."""
    air = b.vmath("SCALE", _axis(b, f, (0.0, 1.0, 0.0)), scale=b.driven(f, "b4d_pf_wind", "var * 0.01"))
    v = b.attr("velocity", "FLOAT_VECTOR")
    rate = b.math("SUBTRACT", 1.0, b.math("POWER", b.driven(f, "b4d_pf_response", "max(1 - var / 100, 0)"), dt))
    w = _fields(b, f)
    if w is not None:
        rate = b.math("MULTIPLY", rate, w)
    return b.store(geo, "velocity", "FLOAT_VECTOR", b.vmath("ADD", v, b.vmath("SCALE", b.vmath("SUBTRACT", air, v), scale=rate)))


def rotation(b, geo, f, dt):
    """Swirls particles round the Rotation object's Y axis (shown), counter-clockwise seen from above."""
    pos = b.new("GeometryNodeInputPosition").outputs[0]
    axis = _axis(b, f, (0.0, 0.0, 1.0))
    r = b.vmath("SUBTRACT", pos, _centre(b, f))
    tangent = b.vmath("NORMALIZE", b.vmath("CROSS_PRODUCT", axis, r))
    return _push(b, geo, b.vmath("SCALE", tangent, scale=b.driven(f, "b4d_pf_strength", "var * 0.01")), dt, f)


def attractor(b, geo, f, dt):
    """Pulls particles towards its centre (pushes them away with a negative Strength), no faster than Speed Limit."""
    pos = b.new("GeometryNodeInputPosition").outputs[0]
    to = b.vmath("NORMALIZE", b.vmath("SUBTRACT", _centre(b, f), pos))
    geo = _push(b, geo, b.vmath("SCALE", to, scale=b.driven(f, "b4d_pf_strength", "var * 0.01")), dt, f)
    v = b.attr("velocity", "FLOAT_VECTOR")
    lim = b.driven(f, "b4d_pf_limit", "var * 0.01 if var > 0 else 1e9")
    keep = b.math("MINIMUM", b.math("DIVIDE", lim, b.math("MAXIMUM", b.vmath("LENGTH", v), 1e-9)), 1.0)
    return b.store(geo, "velocity", "FLOAT_VECTOR", b.vmath("SCALE", v, scale=keep))


def field_force(b, geo, f, dt):
    """Pushes particles along its Z axis (shown) as hard as its fields say: the force is where its fields are."""
    acc = b.vmath("SCALE", _axis(b, f, (0.0, 1.0, 0.0)), scale=b.driven(f, "b4d_pf_strength", "var * 0.01"))
    return _push(b, geo, acc, dt, f)


def turbulence(b, geo, f, dt):
    t = b.new("GeometryNodeInputSceneTime").outputs["Seconds"]
    # 3D noise drifting through time costs about half of 4D noise for each particle (measured at 1M particles)
    noise = b.new("ShaderNodeTexNoise", noise_dimensions="3D")
    noise.inputs["Detail"].default_value = 0.0
    pos = b.new("GeometryNodeInputPosition").outputs[0]
    drift = b.vmath("SCALE", (1.0, 0.71, 1.37), scale=b.math("MULTIPLY", t, b.driven(f, "b4d_pf_frequency")))
    b.put(noise.inputs["Vector"], b.vmath("ADD", b.vmath("SCALE", pos, scale=b.driven(f, "b4d_pf_scale", "1 / max(var * 0.01, 1e-4)")), drift))
    b.put(noise.inputs["Scale"], 1.0)
    centred = b.vmath("MULTIPLY_ADD", noise.outputs["Color"], (4.0, 4.0, 4.0), c=(-2.0, -2.0, -2.0))
    acc = b.vmath("SCALE", centred, scale=b.driven(f, "b4d_pf_strength", "var * 0.01"))
    return _push(b, geo, acc, dt, f)


# --- mappers -----------------------------------------------------------------------------------------------------

def ramp_group(m):
    """The Color Mapper's own gradient, kept in a small node group of its own so rebuilding the particle nodes keeps
    it. Factor 0..1 in, colour out."""
    name = f"Blenda Color Mapper [{m.name}]"
    g = bpy.data.node_groups.get(m.get("b4d_ramp", "")) or bpy.data.node_groups.get(name)
    if g is None:
        g = bpy.data.node_groups.new(name, "GeometryNodeTree")
        g.interface.new_socket("Factor", in_out="INPUT", socket_type="NodeSocketFloat")
        g.interface.new_socket("Color", in_out="OUTPUT", socket_type="NodeSocketColor")
        gi, go = g.nodes.new("NodeGroupInput"), g.nodes.new("NodeGroupOutput")
        ramp = g.nodes.new("ShaderNodeValToRGB")
        ramp.name = "Gradient"
        els = ramp.color_ramp.elements
        els[0].color = (1.0, 0.85, 0.25, 1.0)
        els[1].color = (0.55, 0.05, 0.6, 1.0)
        g.links.new(gi.outputs[0], ramp.inputs[0])
        g.links.new(ramp.outputs[0], go.inputs[0])
        g.use_fake_user = False
    m["b4d_ramp"] = g.name
    return g


def _source(b, m):
    """The mapper's input, 0..1: Age % (0 at birth, 1 at the end of the lifetime) or Speed (1 at Maximum Speed)."""
    if m.b4d_pm_mode == "SPEED":
        f = b.math("DIVIDE", b.vmath("LENGTH", b.attr("velocity", "FLOAT_VECTOR")),
                   b.driven(m, "b4d_pm_max_speed", "max(var * 0.01, 1e-6)"))
    else:
        life = b.attr("lifetime", "FLOAT")
        f = b.math("MULTIPLY", b.math("DIVIDE", b.attr("age", "FLOAT"), b.math("MAXIMUM", life, 1e-6)),
                   b.math("GREATER_THAN", life, 0.0))
    return b.math("MINIMUM", b.math("MAXIMUM", f, 0.0), 1.0)


def _blend(b, m, old, new):
    """old -> new by the mapper's Strength."""
    return b.math("MULTIPLY_ADD", b.math("SUBTRACT", new, old), b.driven(m, "b4d_pm_strength", "var / 100"), old)


def color_mapper(b, geo, m, dt):
    """Colours particles from its gradient; with Map Into Luminance, the gradient's brightness also sets how much
    light each particle gives off (up to Luminance)."""
    grp = b.new("GeometryNodeGroup")
    grp.node_tree = ramp_group(m)
    b.put(grp.inputs[0], _source(b, m))
    grad = grp.outputs[0]
    if m.b4d_pm_into_color:
        mix = b.new("ShaderNodeMix", data_type="RGBA", blend_type="MIX")
        b.put(mix.inputs["Factor"], b.driven(m, "b4d_pm_strength", "var / 100"))
        b.put(mix.inputs["A"], b.attr("Color", "FLOAT_COLOR"))
        b.put(mix.inputs["B"], grad)
        geo = b.store(geo, "Color", "FLOAT_COLOR", mix.outputs["Result"])
    if m.b4d_pm_into_lum:
        hsv = b.new("FunctionNodeSeparateColor", mode="HSV")
        b.put(hsv.inputs[0], grad)
        lum = b.math("MULTIPLY", hsv.outputs[2], b.driven(m, "b4d_pm_lum"))
        geo = b.store(geo, "luminance", "FLOAT", _blend(b, m, b.attr("luminance", "FLOAT"), lum))
    return geo


def curve_group(m):
    """The Data Mapper's curve (0..1 in, 0..1 out), in a node group of its own so a rebuild keeps it."""
    name = f"Blenda Data Mapper [{m.name}]"
    g = bpy.data.node_groups.get(m.get("b4d_curve", "")) or bpy.data.node_groups.get(name)
    if g is None:
        g = bpy.data.node_groups.new(name, "GeometryNodeTree")
        g.interface.new_socket("Factor", in_out="INPUT", socket_type="NodeSocketFloat")
        g.interface.new_socket("Value", in_out="OUTPUT", socket_type="NodeSocketFloat")
        gi, go = g.nodes.new("NodeGroupInput"), g.nodes.new("NodeGroupOutput")
        c = g.nodes.new("ShaderNodeFloatCurve")
        c.name = "Curve"
        g.links.new(gi.outputs[0], c.inputs["Value"])
        g.links.new(c.outputs[0], go.inputs[0])
    m["b4d_curve"] = g.name
    return g


def data_mapper(b, geo, m, dt):
    """Maps Age % or Speed through its curve into Lower..Upper, and sets that on the particles' Radius (% of the
    radius they were born with), Luminance, Opacity (%) or Speed (cm/s), by Strength."""
    grp = b.new("GeometryNodeGroup")
    grp.node_tree = curve_group(m)
    b.put(grp.inputs[0], _source(b, m))
    lo, hi = b.driven(m, "b4d_pm_lower"), b.driven(m, "b4d_pm_upper")
    val = b.math("MULTIPLY_ADD", grp.outputs[0], b.math("SUBTRACT", hi, lo), lo)
    target = m.b4d_pm_target
    if target == "RADIUS":
        r = b.math("MULTIPLY", b.attr("birth_radius", "FLOAT"), b.math("MULTIPLY", val, 0.01))
        return b.store(geo, "radius", "FLOAT", _blend(b, m, b.attr("radius", "FLOAT"), r))
    if target == "LUMINANCE":
        return b.store(geo, "luminance", "FLOAT", _blend(b, m, b.attr("luminance", "FLOAT"), val))
    if target == "OPACITY":
        clear = b.math("SUBTRACT", 1.0, b.math("MULTIPLY", val, 0.01))
        return b.store(geo, "transparency", "FLOAT", _blend(b, m, b.attr("transparency", "FLOAT"), clear))
    v = b.attr("velocity", "FLOAT_VECTOR")                 # Speed: keeps the direction, sets how fast
    sp = _blend(b, m, b.vmath("LENGTH", v), b.math("MULTIPLY", val, 0.01))
    return b.store(geo, "velocity", "FLOAT_VECTOR", b.vmath("SCALE", b.vmath("NORMALIZE", v), scale=sp))


def colliders(scene):
    """The objects particles hit: every mesh with a Collider Body (or Rigid Body) tag, shown in the viewport."""
    return sorted((o for o in scene.objects if o.type == "MESH" and o.rigid_body is not None and not o.hide_viewport
                   and o.visible_get()), key=lambda o: o.name)


def pushable(o):
    """A collider that particles can move: a Rigid Body (not a Collider Body, not animated)."""
    return o.rigid_body is not None and o.rigid_body.type == "ACTIVE" and not o.rigid_body.kinematic


def collide(b, geo, c, dt):
    """Particles that would reach a collider this step bounce off it (losing Bounce's share of their speed into it and
    Friction's share along it) or die there. A ray along each particle's path, as long as this step's travel plus its
    radius, finds the hit. With Push Objects, what each hit takes from a particle (its mass times the speed it loses)
    is added up for every Rigid Body hit and handed out of the simulation, for the bodies to be pushed by it."""
    hits = colliders(b.scene)
    if not hits:
        return geo
    push = c.b4d_pc_push and any(pushable(o) for o in hits)
    join = b.new("GeometryNodeJoinGeometry")
    for i, o in enumerate(hits):
        g = b.object_info(o).outputs["Geometry"]
        if push:                                        # which collider a ray hit: its number on every face
            st = b.new("GeometryNodeStoreNamedAttribute", data_type="FLOAT", domain="FACE")
            b.l.new(g, st.inputs["Geometry"]); st.inputs["Name"].default_value = "_cid"; st.inputs["Value"].default_value = float(i)
            g = st.outputs[0]
        b.l.new(g, join.inputs[0])
    v = b.attr("velocity", "FLOAT_VECTOR")
    speed = b.vmath("LENGTH", v)
    way = b.vmath("NORMALIZE", v)
    rc = b.new("GeometryNodeRaycast", data_type="FLOAT")
    b.l.new(join.outputs[0], rc.inputs["Target Geometry"])
    b.put(rc.inputs["Source Position"], b.new("GeometryNodeInputPosition").outputs[0])
    b.put(rc.inputs["Ray Direction"], way)
    b.put(rc.inputs["Ray Length"], b.math("MULTIPLY_ADD", speed, dt, b.attr("radius", "FLOAT")))
    if push:
        b.put(rc.inputs["Attribute"], b.attr("_cid", "FLOAT"))
    hit = b.math("MULTIPLY", rc.outputs["Is Hit"], b.math("GREATER_THAN", speed, 1e-6))
    kill = c.b4d_pc_mode == "KILL"
    if kill:
        bounced = b.xyz(0.0, 0.0, 0.0)
    else:
        n = b.vmath("NORMALIZE", rc.outputs["Hit Normal"])
        into = b.vmath("SCALE", n, scale=b.vmath("DOT_PRODUCT", v, n))     # the part of the velocity into the surface
        along = b.vmath("SUBTRACT", v, into)
        bounced = b.vmath("SUBTRACT", b.vmath("SCALE", along, scale=b.driven(c, "b4d_pc_friction", "1 - var / 100")),
                          b.vmath("SCALE", into, scale=b.driven(c, "b4d_pc_bounce", "var / 100")))
    rest = b.vmath("SUBTRACT", rc.outputs["Hit Position"], b.vmath("SCALE", way, scale=b.attr("radius", "FLOAT")))
    # one evaluation of the ray for every result (a field read after a change would cast it again from the new state)
    cap = b.new("GeometryNodeCaptureAttribute", domain="POINT")
    cap.capture_items.new("BOOLEAN", "hit"); cap.capture_items.new("VECTOR", "vel"); cap.capture_items.new("VECTOR", "pos")
    b.l.new(geo, cap.inputs["Geometry"])
    b.put(cap.inputs["hit"], hit); b.put(cap.inputs["vel"], bounced); b.put(cap.inputs["pos"], rest)
    if push:
        cap.capture_items.new("VECTOR", "imp"); cap.capture_items.new("FLOAT", "cid")
        mass = b.driven(c, "b4d_pc_mass", "var * 0.001")                   # grams to kg
        b.put(cap.inputs["imp"], b.vmath("SCALE", b.vmath("SUBTRACT", v, bounced), scale=mass))
        b.put(cap.inputs["cid"], rc.outputs["Attribute"])
        _hand_out(b, c, hits, cap)
    if kill:
        dead = b.new("GeometryNodeDeleteGeometry", domain="POINT")
        b.l.new(cap.outputs["Geometry"], dead.inputs["Geometry"]); b.put(dead.inputs["Selection"], cap.outputs["hit"])
        return dead.outputs[0]
    geo = b.store(cap.outputs["Geometry"], "velocity", "FLOAT_VECTOR", cap.outputs["vel"], selection=cap.outputs["hit"])
    sp = b.new("GeometryNodeSetPosition")
    b.l.new(geo, sp.inputs["Geometry"]); b.put(sp.inputs["Selection"], cap.outputs["hit"]); b.put(sp.inputs["Position"], cap.outputs["pos"])
    return sp.outputs[0]


def _hand_out(b, c, hits, cap):
    """The push on each Rigid Body this step (kg m/s), as one loose vertex each with a "b4d_push" attribute: the
    smallest thing that can leave the simulation and be read after it (loose vertices are neither drawn nor rendered)."""
    bodies = [(i, o) for i, o in enumerate(hits) if pushable(o)]
    sw = b.new("GeometryNodeIndexSwitch", data_type="VECTOR")
    while len(sw.inputs) - 2 < len(bodies):
        sw.index_switch_items.new()
    # only the few particles that hit something this step are summed: one pass over all of them, not one per body
    hitters = b.new("GeometryNodeDeleteGeometry", domain="POINT")
    b.l.new(cap.outputs["Geometry"], hitters.inputs["Geometry"])
    b.put(hitters.inputs["Selection"], b.math("SUBTRACT", 1.0, cap.outputs["hit"]))
    for k, (i, o) in enumerate(bodies):
        st = b.new("GeometryNodeAttributeStatistic", data_type="FLOAT_VECTOR", domain="POINT")
        b.l.new(hitters.outputs[0], st.inputs["Geometry"])
        b.put(st.inputs["Selection"], b.math("COMPARE", cap.outputs["cid"], float(i), 0.5))
        b.put(st.inputs["Attribute"], cap.outputs["imp"])
        b.put(sw.inputs[str(k)], st.outputs["Sum"])
    b.put(sw.inputs["Index"], b.new("GeometryNodeInputIndex").outputs[0])
    pts = b.new("GeometryNodePoints"); pts.inputs["Count"].default_value = len(bodies)
    mesh = b.new("GeometryNodePointsToVertices")
    b.l.new(pts.outputs[0], mesh.inputs["Points"])
    b.push.append((b.store(mesh.outputs["Mesh"], "b4d_push", "FLOAT_VECTOR", sw.outputs[0]), [o.name for _i, o in bodies]))


# --- the step ----------------------------------------------------------------------------------------------------

def integrate(b, geo, dt):
    """Move every particle by its velocity, age it, and remove those past their lifetime."""
    age = b.math("ADD", b.attr("age", "FLOAT"), dt)
    life = b.attr("lifetime", "FLOAT")
    dead = b.math("MULTIPLY", b.math("GREATER_THAN", life, 0.0), b.math("GREATER_THAN", age, life))
    # (the aged value is stored after the removal: the Delete node's field reads the points before it)
    kill = b.new("GeometryNodeDeleteGeometry", domain="POINT")
    b.l.new(geo, kill.inputs["Geometry"]); b.put(kill.inputs["Selection"], dead)
    geo = b.store(kill.outputs[0], "age", "FLOAT", b.math("ADD", b.attr("age", "FLOAT"), dt))
    sp = b.new("GeometryNodeSetPosition")
    b.l.new(geo, sp.inputs["Geometry"])
    b.put(sp.inputs["Offset"], b.vmath("SCALE", b.attr("velocity", "FLOAT_VECTOR"), scale=dt))
    return sp.outputs[0]


def friction(b, geo, f, dt):
    """Slows particles down: velocity loses Friction % of itself every second."""
    keep = b.math("POWER", b.driven(f, "b4d_pf_friction", "max(1 - var / 100, 0)"), dt)
    w = _fields(b, f)
    if w is not None:                                       # where the fields are weaker, it slows them less
        keep = b.math("SUBTRACT", 1.0, b.math("MULTIPLY", w, b.math("SUBTRACT", 1.0, keep)))
    v = b.vmath("SCALE", b.attr("velocity", "FLOAT_VECTOR"), scale=keep)
    return b.store(geo, "velocity", "FLOAT_VECTOR", v)


def _frame_seed(b, salt):
    frame = b.new("GeometryNodeInputSceneTime").outputs["Frame"]
    return b.math("ADD", b.math("MULTIPLY", frame, 7919.0), float(salt))


def kill(b, geo, k, dt):
    """Removes particles: inside its area (everywhere, a ball or a box around the Kill object), each with Chance %
    per second (100: at once)."""
    pos = b.new("GeometryNodeInputPosition").outputs[0]
    inside = None
    if k.b4d_pk_area != "EVERYWHERE":
        inv = b.new("FunctionNodeInvertMatrix")
        b.put(inv.inputs["Matrix"], b.object_info(k).outputs["Transform"])
        tp = b.new("FunctionNodeTransformPoint")
        b.put(tp.inputs["Vector"], pos); b.put(tp.inputs["Transform"], inv.outputs["Matrix"])
        local = tp.outputs[0]
        if k.b4d_pk_area == "SPHERE":
            inside = b.math("LESS_THAN", b.vmath("LENGTH", local), b.driven(k, "b4d_pk_radius", "var * 0.01"))
        else:
            sep = b.new("ShaderNodeSeparateXYZ"); b.put(sep.inputs[0], local)
            inside = 1.0
            for axis, i in ((0, 0), (2, 1), (1, 2)):              # Blender X, Z, Y = shown X, Y, Z
                half = b.driven(k, f"b4d_pk_size[{i}]", "var * 0.005")
                inside = b.math("MULTIPLY", inside, b.math("LESS_THAN", b.math("ABSOLUTE", sep.outputs[axis]), half))
    p = b.driven(k, "b4d_pk_chance", "min(max(var / 100, 0), 1)")
    step = b.math("SUBTRACT", 1.0, b.math("POWER", b.math("SUBTRACT", 1.0, p), dt))     # the chance in this step
    hit = b.math("LESS_THAN", b.rand(b.attr("id", "INT"), _frame_seed(b, 0.0), 91), b.math("MAXIMUM", step, b.math("GREATER_THAN", p, 0.9999)))
    dead = hit if inside is None else b.math("MULTIPLY", hit, inside)
    dg = b.new("GeometryNodeDeleteGeometry", domain="POINT")
    b.l.new(geo, dg.inputs["Geometry"]); b.put(dg.inputs["Selection"], dead)
    return dg.outputs[0]


def spin(b, geo, s, dt):
    """Turns the particles (their "rotation", which clones and instances follow): a turn every Time seconds, spread
    by Variation, slowed by Friction % per second of their age, about a random axis, their direction of travel or
    a set axis."""
    ident = b.attr("id", "INT")
    sec = b.math("MAXIMUM", b.driven(s, "b4d_ps_time"), 0.01)
    var = b.driven(s, "b4d_ps_var", "var / 100")
    rate = b.math("DIVIDE", 2 * math.pi, sec)
    rate = b.math("MULTIPLY", rate, b.math("MAXIMUM", b.math("MULTIPLY_ADD", b.math("SUBTRACT", b.rand(ident, 0.0, 95), 0.5), var, 1.0), 0.0))
    keep = b.math("POWER", b.driven(s, "b4d_ps_friction", "max(1 - var / 100, 0)"), b.attr("age", "FLOAT"))
    angle = b.math("MULTIPLY", b.math("MULTIPLY", rate, keep), dt)
    mode = s.b4d_ps_axis
    if mode == "RANDOM":
        axis = _unit(b, b.rand(ident, 0.0, 96), b.rand(ident, 0.0, 97))
    elif mode == "TRAVEL":
        axis = b.vmath("NORMALIZE", b.vmath("ADD", b.attr("velocity", "FLOAT_VECTOR"), b.xyz(0.0, 0.0, 1e-6)))
    else:                                                       # shown X, Y, Z = Blender X, Z, Y
        axis = b.vmath("NORMALIZE", b.xyz(b.driven(s, "b4d_ps_vector[0]"), b.driven(s, "b4d_ps_vector[2]"), b.driven(s, "b4d_ps_vector[1]")))
    aa = b.new("FunctionNodeAxisAngleToRotation")
    b.put(aa.inputs["Axis"], axis); b.put(aa.inputs["Angle"], angle)
    rr = b.new("FunctionNodeRotateRotation", rotation_space="GLOBAL")
    b.put(rr.inputs["Rotation"], b.attr("rotation", "QUATERNION")); b.put(rr.inputs["Rotate By"], aa.outputs[0])
    return b.store(geo, "rotation", "QUATERNION", rr.outputs[0])


STAGES = {"pt_emitter": None, "pt_kill": kill, "pt_spin": spin, "pt_wind": wind, "pt_rotation": rotation,
          "pt_attractor": attractor, "pt_fieldforce": field_force, "pt_gravity": gravity, "pt_turbulence": turbulence, "pt_friction": friction,
          "pt_colormapper": color_mapper, "pt_datamapper": data_mapper, "pt_collide": collide}


def needs(stages):
    """Extra attributes the stages read or write: birth_radius (a Data Mapper on Radius), luminance, transparency."""
    out = set()
    for k, o in stages:
        if k == "pt_datamapper":
            out.add({"RADIUS": "birth_radius", "LUMINANCE": "luminance", "OPACITY": "transparency"}.get(o.b4d_pm_target, ""))
        elif k == "pt_colormapper" and o.b4d_pm_into_lum:
            out.add("luminance")
        elif k == "pt_spin":
            out.add("rotation")
    out.discard("")
    return out


def _mdriven(nt, owner, path, expr="var"):
    """A Value node in a material, driven by owner.path."""
    n = nt.nodes.new("ShaderNodeValue")
    d = n.outputs[0].driver_add("default_value").driver
    d.type = "SCRIPTED"
    v = d.variables.new(); v.name = "var"; v.type = "SINGLE_PROP"
    v.targets[0].id = owner
    v.targets[0].data_path = path
    d.expression = expr
    return n.outputs[0]


def _mmath(nt, op, a, b=None):
    m = nt.nodes.new("ShaderNodeMath"); m.operation = op
    for i, x in enumerate((a, b)):
        if x is None:
            continue
        if hasattr(x, "is_output"):
            nt.links.new(x, m.inputs[i])
        else:
            m.inputs[i].default_value = x
    return m.outputs[0]


def _lit(nt, bsdf, a):
    """Luminance (0 unless a mapper sets it): the particle gives off its own colour's light."""
    lum = nt.nodes.new("ShaderNodeAttribute"); lum.attribute_name = "luminance"
    nt.links.new(a.outputs["Color"], bsdf.inputs["Emission Color"])
    nt.links.new(lum.outputs["Fac"], bsdf.inputs["Emission Strength"])


def material(group_ob):
    """The group's own material, built for its Render mode. Each particle's colour is the Color attribute.
    Solid: plain spheres. Soft: opaque in the middle, fading to fully clear at the rim (Falloff shapes the fade,
    Opacity scales it). Glow: the same soft fade, lit by itself. Building it again keeps the simulation's cache."""
    name = f"Blenda Particles [{group_ob.name}]"
    mat = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    a = nt.nodes.new("ShaderNodeAttribute"); a.attribute_name = "Color"
    clear_ = nt.nodes.new("ShaderNodeAttribute"); clear_.attribute_name = "transparency"   # 0 unless a Data Mapper sets it
    mode = group_ob.b4d_pg_render
    if mode == "VOLUME":
        pv = nt.nodes.new("ShaderNodeVolumePrincipled")
        pv.inputs["Density Attribute"].default_value = ""
        col = nt.nodes.new("ShaderNodeAttribute"); col.attribute_name = "color"
        den = nt.nodes.new("ShaderNodeAttribute"); den.attribute_name = "density"
        # wisps: a noise through the cloud takes density away, as much as Noise says
        tc = nt.nodes.new("ShaderNodeTexCoord")
        nz = nt.nodes.new("ShaderNodeTexNoise"); nz.inputs["Detail"].default_value = 6.0
        nt.links.new(tc.outputs["Object"], nz.inputs["Vector"])
        nt.links.new(_mdriven(nt, group_ob, "b4d_pg_noise_scale", "1 / max(var * 0.01, 1e-3)"), nz.inputs["Scale"])
        mr = nt.nodes.new("ShaderNodeMapRange")
        mr.inputs["From Min"].default_value, mr.inputs["From Max"].default_value = 0.35, 0.65
        nt.links.new(nz.outputs["Factor"], mr.inputs["Value"])
        amt = _mdriven(nt, group_ob, "b4d_pg_noise", "var / 100")
        wisp = _mmath(nt, "ADD", _mmath(nt, "MULTIPLY", amt, mr.outputs["Result"]), _mmath(nt, "SUBTRACT", 1.0, amt))
        mask = nt.nodes.new("ShaderNodeAttribute"); mask.attribute_name = "mask"
        inside = _mmath(nt, "MULTIPLY", den.outputs["Fac"], mask.outputs["Fac"])
        total = _mmath(nt, "MULTIPLY", _mmath(nt, "MULTIPLY", inside, wisp), _mdriven(nt, group_ob, "b4d_pg_density"))
        nt.links.new(total, pv.inputs["Density"])
        nt.links.new(col.outputs["Vector"], pv.inputs["Color"])
        glow = nt.nodes.new("ShaderNodeAttribute"); glow.attribute_name = "glow"     # luminance (none if unmapped)
        nt.links.new(col.outputs["Vector"], pv.inputs["Emission Color"])
        nt.links.new(_mmath(nt, "MULTIPLY", glow.outputs["Fac"], mask.outputs["Fac"]), pv.inputs["Emission Strength"])
        nt.links.new(pv.outputs[0], out.inputs["Volume"])
    elif mode == "SOLID":
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        nt.links.new(a.outputs["Color"], bsdf.inputs["Base Color"])
        _lit(nt, bsdf, a)
        nt.links.new(_mmath(nt, "SUBTRACT", 1.0, clear_.outputs["Fac"]), bsdf.inputs["Alpha"])
        nt.links.new(bsdf.outputs[0], out.inputs["Surface"])
    else:
        # how far from the rim: 1 where the sphere faces the camera (its middle), 0 at its outline
        lw = nt.nodes.new("ShaderNodeLayerWeight"); lw.inputs["Blend"].default_value = 0.5
        centre = _mmath(nt, "SUBTRACT", 1.0, lw.outputs["Facing"])
        fade = _mmath(nt, "POWER", centre, _mdriven(nt, group_ob, "b4d_pg_falloff"))
        alpha = _mmath(nt, "MULTIPLY", _mmath(nt, "MULTIPLY", fade, _mdriven(nt, group_ob, "b4d_pg_opacity", "var / 100")),
                       _mmath(nt, "SUBTRACT", 1.0, clear_.outputs["Fac"]))
        if mode == "GLOW":
            surf = nt.nodes.new("ShaderNodeEmission")
            nt.links.new(a.outputs["Color"], surf.inputs["Color"])
            lum = nt.nodes.new("ShaderNodeAttribute"); lum.attribute_name = "luminance"
            nt.links.new(_mmath(nt, "ADD", _mdriven(nt, group_ob, "b4d_pg_glow"), lum.outputs["Fac"]), surf.inputs["Strength"])
        else:
            surf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            nt.links.new(a.outputs["Color"], surf.inputs["Base Color"])
            _lit(nt, surf, a)
        clear = nt.nodes.new("ShaderNodeBsdfTransparent")
        mix = nt.nodes.new("ShaderNodeMixShader")
        nt.links.new(alpha, mix.inputs["Fac"])
        nt.links.new(clear.outputs[0], mix.inputs[1])
        nt.links.new(surf.outputs[0], mix.inputs[2])
        nt.links.new(mix.outputs[0], out.inputs["Surface"])
    for i, n in enumerate(nt.nodes):
        n.location = ((i % 6) * 200.0 - 1000.0, -(i // 6) * 220.0)
    return mat


def build(group_ob, stages, scene):
    """The Particle Group's node tree: stages = [(kind, object)] in Object Manager order."""
    name = f"Blenda Particles [{group_ob.name}]"
    tree = bpy.data.node_groups.get(name)
    if tree is None:
        tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
    tree.nodes.clear()
    tree.interface.clear()
    tree.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    tree.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    tree["b4d_owner"] = group_ob.name
    b = B(tree, scene)
    b.needs = needs(stages)
    gi, go = b.new("NodeGroupInput"), b.new("NodeGroupOutput")
    sim_in, sim_out = b.new("GeometryNodeSimulationInput"), b.new("GeometryNodeSimulationOutput")
    sim_in.pair_with_output(sim_out)
    sim_out.state_items.new("INT", "Next ID")
    start = b.new("GeometryNodePoints")
    start.inputs["Count"].default_value = 0
    b.l.new(start.outputs[0], sim_in.inputs["Geometry"])
    dt = sim_in.outputs["Delta Time"]
    geo, next_id = sim_in.outputs["Geometry"], sim_in.outputs["Next ID"]
    for kind, ob in stages:
        if kind in ("pt_emitter", "pt_meshemitter", "pt_splineemitter"):
            geo, next_id = emit(b, geo, next_id, ob, dt)
        elif STAGES.get(kind):
            geo = STAGES[kind](b, geo, ob, dt)
    geo = integrate(b, geo, dt)
    b.l.new(geo, sim_out.inputs["Geometry"])
    bodies = []
    if b.push:                                          # the pushes leave the zone as their own state
        sim_out.state_items.new("GEOMETRY", "Push")
        pj = b.new("GeometryNodeJoinGeometry")
        for g, names in reversed(b.push):              # (a multi-input lists the last link first)
            b.l.new(g, pj.inputs[0])
        for _g, names in b.push:
            bodies += names
        b.l.new(pj.outputs[0], sim_out.inputs["Push"])
    group_ob["b4d_push_bodies"] = bodies
    b.l.new(next_id, sim_out.inputs["Next ID"])
    out = sim_out.outputs["Geometry"]
    # the viewport: Dots draws every particle small; Draw Radius at its own size. Renders always use the radius.
    if group_ob.b4d_pg_draw == "DOTS":
        isv = b.new("GeometryNodeIsViewport").outputs[0]
        r = b.math("MAXIMUM", b.math("MULTIPLY", isv, b.driven(group_ob, "b4d_pg_dot", "var * 0.01")),
                   b.math("MULTIPLY", b.math("SUBTRACT", 1.0, isv), b.attr("radius", "FLOAT")))
        sr = b.new("GeometryNodeSetPointRadius")
        b.l.new(out, sr.inputs["Points"]); b.put(sr.inputs["Radius"], r)
        out = sr.outputs[0]
    out = smoke(b, group_ob, sim_out.outputs["Geometry"], out)
    sm = b.new("GeometryNodeSetMaterial")
    b.l.new(out, sm.inputs["Geometry"])
    sm.inputs["Material"].default_value = material(group_ob)
    final = sm.outputs[0]
    if b.push:
        fj = b.new("GeometryNodeJoinGeometry")
        b.l.new(sim_out.outputs["Push"], fj.inputs[0])
        b.l.new(final, fj.inputs[0])
        final = fj.outputs[0]
    b.l.new(final, go.inputs[0])
    _arrange(tree)
    return tree


def smoke(b, group_ob, pts, shown):
    """Render as Volume: the particles become one cloud. Each voxel takes its density from the nearest particle:
    full at that particle's middle, fading to none at its radius (times Size), shaped by Falloff; and that particle's
    Color. Only built for renders (and the viewport if asked): the branch is skipped otherwise (a Switch evaluates
    only the side it picks), so the simulation's speed is the same."""
    size = b.driven(group_ob, "b4d_pg_vol_size", "var / 100")
    # Grow: a puff spreads as it ages, up to (1 + Grow) times its radius at the end of its life (none if it lives forever)
    life = b.attr("lifetime", "FLOAT")
    aged = b.math("MULTIPLY", b.math("MINIMUM", b.math("DIVIDE", b.attr("age", "FLOAT"), b.math("MAXIMUM", life, 1e-6)), 1.0),
                  b.math("GREATER_THAN", life, 0.0))
    radius = b.math("MULTIPLY", b.attr("radius", "FLOAT"),
                    b.math("ADD", 1.0, b.math("MULTIPLY", aged, b.driven(group_ob, "b4d_pg_vol_grow", "var / 100"))))
    p2v = b.new("GeometryNodePointsToVolume")
    b.l.new(pts, p2v.inputs["Points"])
    p2v.inputs["Resolution Mode"].default_value = "Size"
    b.put(p2v.inputs["Voxel Size"], b.driven(group_ob, "b4d_pg_voxel", "max(var * 0.01, 0.0005)"))
    b.put(p2v.inputs["Radius"], b.math("MULTIPLY", radius, size))
    get = b.new("GeometryNodeGetNamedGrid", data_type="FLOAT")
    b.l.new(p2v.outputs[0], get.inputs["Volume"]); get.inputs["Name"].default_value = "density"
    pos = b.new("GeometryNodeInputPosition").outputs[0]
    near = b.new("GeometryNodeSampleNearest", domain="POINT")
    b.l.new(pts, near.inputs["Geometry"]); b.put(near.inputs["Sample Position"], pos)

    def at(name, typ, data):
        si = b.new("GeometryNodeSampleIndex", data_type=data, domain="POINT")
        b.l.new(pts, si.inputs["Geometry"])
        b.put(si.inputs["Value"], name if not isinstance(name, str) else b.attr(name, typ) if name != "position"
              else b.new("GeometryNodeInputPosition").outputs[0])
        b.l.new(near.outputs["Index"], si.inputs["Index"])
        return si.outputs[0]
    d = b.math("DIVIDE", b.vmath("DISTANCE", pos, at("position", None, "FLOAT_VECTOR")),
               b.math("MAXIMUM", b.math("MULTIPLY", at(radius, None, "FLOAT"), size), 1e-6))
    dens = b.math("POWER", b.math("MAXIMUM", b.math("SUBTRACT", 1.0, d), 0.0), b.driven(group_ob, "b4d_pg_falloff"))
    if "transparency" in b.needs:                           # a Data Mapper on Opacity thins each puff
        dens = b.math("MULTIPLY", dens, b.math("SUBTRACT", 1.0, at("transparency", "FLOAT", "FLOAT")))

    def soften(grid):                       # blur: neighbouring puffs flow into one cloud instead of meeting at seams
        m = b.new("GeometryNodeGridMean", data_type="FLOAT")
        b.l.new(grid, m.inputs["Grid"]); m.inputs["Width"].default_value = 1; m.inputs["Iterations"].default_value = 3
        return m.outputs["Grid"]
    ftg = b.new("GeometryNodeFieldToGrid", data_type="FLOAT")    # one pass over the voxels makes both grids
    vox = b.new("GeometryNodeGridVoxelize", data_type="FLOAT")    # a grid stores whole 8x8x8 blocks as one value: split
    b.l.new(get.outputs["Grid"], vox.inputs["Grid"])                # them into voxels so each gets its own (no square puffs)
    b.l.new(vox.outputs["Grid"], ftg.inputs["Topology"])
    ftg.grid_items.new("FLOAT", "density")
    ftg.grid_items.new("VECTOR", "color")
    b.put(ftg.inputs["density"], dens)
    b.put(ftg.inputs["color"], at("Color", "FLOAT_COLOR", "FLOAT_COLOR"))
    grids = [("density", "FLOAT", soften(ftg.outputs["density"])), ("color", "VECTOR_FLOAT", ftg.outputs["color"]),
             ("mask", "FLOAT", soften(vox.outputs["Grid"]))]
    if "luminance" in b.needs:                              # light from inside the smoke, as fire gives
        ftg.grid_items.new("FLOAT", "glow")
        b.put(ftg.inputs["glow"], at("luminance", "FLOAT", "FLOAT"))
        grids.append(("glow", "FLOAT", ftg.outputs["glow"]))
    vol = p2v.outputs[0]
    # Field to Grid gives the space between particles a small density of its own (its background): "mask" (1 inside a
    # puff, 0 everywhere else) is kept so the material can clear it
    for name, data, grid in grids:
        st = b.new("GeometryNodeStoreNamedGrid", data_type=data)
        b.l.new(vol, st.inputs["Volume"]); st.inputs["Name"].default_value = name
        b.l.new(grid, st.inputs["Grid"])
        vol = st.outputs[0]
    # use it: the render mode is Volume, and this is a render (or Show in Viewport is on)
    isv = b.new("GeometryNodeIsViewport").outputs[0]
    want = b.math("MULTIPLY", b.driven(group_ob, "b4d_pg_render", "var > 2.5"),
                  b.math("MAXIMUM", b.math("SUBTRACT", 1.0, isv), b.driven(group_ob, "b4d_pg_vol_view")))
    sw = b.new("GeometryNodeSwitch", input_type="GEOMETRY")
    b.put(sw.inputs["Switch"], b.math("GREATER_THAN", want, 0.5))
    b.l.new(shown, sw.inputs["False"]); b.l.new(vol, sw.inputs["True"])
    return sw.outputs[0]


def _arrange(tree):
    """Spread the nodes left to right in the order they were made, so the tree can be read if opened."""
    for i, node in enumerate(tree.nodes):
        node.location = ((i // 12) * 220.0, -(i % 12) * 160.0)
