# SPDX-License-Identifier: GPL-3.0-or-later
"""Particles: emitters, Particle Groups, forces and mappers in the Object Manager (Simulate menu).

How it works, as users expect it:
- An emitter only sets how a particle starts: where it is born, how fast and which way it goes, how long it lives,
  its radius and colour. Making the first emitter makes a Particle Group too and links the emitter to it.
- A Particle Group holds the particles. It is a mesh object with one Geometry Nodes simulation (particles_nodes.py)
  built from the emitters linked to it and the forces and mappers that act on it.
- Forces and mappers change the particles every frame, top to bottom in Object Manager order. At the top level they act
  on every group; under a Particle Group they act on that group only. A mapper above an emitter acts one frame late, as
  the particles that emitter makes don't exist yet when it runs.
- Particles draw as dots in the viewport and render as spheres of their radius; their colour is the "color" attribute,
  which the group's material reads and any material can read with an Attribute node.
sync() runs after scene updates and builds a group's nodes again only when its stages change."""
import math

import bpy
import gpu
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import kinds
from . import particles_nodes as pn

GROUP = "pt_group"
EMITTER = "pt_emitter"
MESH_EMITTER = "pt_meshemitter"
SPLINE_EMITTER = "pt_splineemitter"
EMITTERS = (EMITTER, MESH_EMITTER, SPLINE_EMITTER)
FORCES = ("pt_gravity", "pt_wind", "pt_turbulence", "pt_rotation", "pt_attractor", "pt_fieldforce", "pt_friction")
MAPPERS = ("pt_colormapper", "pt_datamapper")
MOD = "Blenda Particles"
LABELS = {"pt_emitter": "Basic Emitter", "pt_meshemitter": "Mesh Emitter", "pt_splineemitter": "Spline Emitter", "pt_kill": "Kill", "pt_spin": "Spin", "pt_wind": "Wind", "pt_rotation": "Rotation",
          "pt_attractor": "Attractor", "pt_fieldforce": "Field Force", "pt_collide": "Collide", "pt_group": "Particle Group", "pt_gravity": "Gravity",
          "pt_turbulence": "Turbulence", "pt_friction": "Friction", "pt_colormapper": "Color Mapper",
          "pt_datamapper": "Data Mapper"}
TIPS = {"pt_emitter": "Makes particles: where they are born, how fast and which way they go, how long they live",
        "pt_meshemitter": "Makes particles from an object: on its surface, at its points or inside it",
        "pt_splineemitter": "Makes particles from a spline: at its points or anywhere along it",
        "pt_wind": "Blows particles along its Z axis: they take on the wind's speed",
        "pt_rotation": "Swirls particles round its Y axis, like a whirlpool",
        "pt_attractor": "Pulls particles towards its centre (or pushes them away)",
        "pt_fieldforce": "Pushes particles along its Z axis wherever its fields reach, as hard as they say",
        "pt_kill": "Removes particles: everywhere or inside its ball or box, at once or by a chance each second",
        "pt_spin": "Turns particles as they fly, so the clones or objects that follow them tumble",
        "pt_collide": "Particles hit objects that have a Collider Body tag: they bounce off them or die there",
        "pt_group": "Holds particles: emitters linked to it fill it, forces and mappers under it act only on it",
        "pt_gravity": "Pulls particles down (along the Gravity object's -Y), faster and faster",
        "pt_turbulence": "Pushes particles around in a swirling noise",
        "pt_friction": "Slows particles down, as air does: it tames turbulence",
        "pt_colormapper": "Colours particles from a gradient, by their age or their speed; it can set their light too",
        "pt_datamapper": "Changes the particles' size, light, opacity or speed through a curve, by their age or their speed"}
ICONS = {"pt_emitter": "PARTICLES", "pt_meshemitter": "MOD_PARTICLES", "pt_splineemitter": "PARTICLE_PATH", "pt_wind": "FORCE_WIND", "pt_rotation": "FORCE_VORTEX", "pt_attractor": "FORCE_MAGNETIC",
         "pt_fieldforce": "FORCE_HARMONIC", "pt_kill": "X", "pt_spin": "DRIVER_ROTATIONAL_DIFFERENCE", "pt_collide": "MOD_PHYSICS", "pt_group": "PARTICLE_POINT", "pt_gravity": "FORCE_FORCE",
         "pt_turbulence": "FORCE_TURBULENCE", "pt_friction": "FORCE_DRAG", "pt_colormapper": "COLOR", "pt_datamapper": "FCURVE"}
ORDER = ("pt_emitter", "pt_meshemitter", "pt_splineemitter", "pt_group", "pt_gravity", "pt_wind", "pt_turbulence", "pt_rotation",
         "pt_attractor", "pt_fieldforce", "pt_friction", "pt_colormapper", "pt_datamapper", "pt_spin", "pt_kill", "pt_collide")


def kind(ob):
    k = ob.get("b4d_type") if ob is not None else None
    return k if k in LABELS else None


def enabled(ob):
    return bool(ob.get("_b4d_enabled", True)) and not ob.hide_viewport


# --- settings ------------------------------------------------------------------------------------------------------

def _live(self, context):
    """A changed value reaches the particles through its driver; the simulation starts over from its first frame."""
    for g in groups(context.scene):
        g.update_tag()
    _restart_bodies(context.scene)


def _restart_bodies(scene):
    """Particles that push Rigid Bodies: when the particles start over, the bodies must too (their cached motion came
    from the old particles)."""
    rbw = scene.rigidbody_world if scene is not None else None
    if rbw is None or not any(g.get("b4d_push_bodies") for g in groups(scene)):
        return
    pc = rbw.point_cache
    pc.frame_end = pc.frame_end                         # (any change to the cache settings marks it out of date)


def _rebuild(self, context):
    """A changed mode changes the group's nodes: the next sync builds them again."""
    for g in groups(bpy.context.scene):
        g["b4d_pt_sig"] = []
    sync(bpy.context.scene)
    _restart_bodies(bpy.context.scene)


def _material(self, context):
    """A new Render mode builds the group's material again; the simulation keeps its cache."""
    if kind(self) == GROUP:
        pn.material(self)


RANGES = {"RADIUS": (100.0, 300.0), "LUMINANCE": (0.0, 5.0), "OPACITY": (100.0, 0.0), "SPEED": (100.0, 0.0)}


def _target(self, context):
    """A new Parameter starts from a range that suits it (grow to 3x, light up, fade out, slow to a stop)."""
    self.b4d_pm_lower, self.b4d_pm_upper = RANGES[self.b4d_pm_target]
    _rebuild(self, context)


def _tag_names(src, keys):
    return [t.name for t in getattr(src, "b4d_ftags", ()) if getattr(t, "kind", "") in keys]


def _selections(self, context, edit_text):
    """Point and Polygon Selections of the emitter's object: its true/false point and face attributes."""
    src = self.b4d_pe_object
    if src is None or src.type != "MESH":
        return []
    names = [a.name for a in src.data.attributes if a.data_type == "BOOLEAN" and a.domain in ("POINT", "FACE")
             and not a.name.startswith((".", "sharp_"))] + _tag_names(src, ("POINT_SEL", "POLY_SEL"))
    return sorted(n for n in set(names) if edit_text.lower() in n.lower())


def _maps(self, context, edit_text):
    """Vertex Maps of the emitter's object: its vertex groups."""
    src = self.b4d_pe_object
    if src is None or src.type != "MESH":
        return []
    names = [g.name for g in src.vertex_groups] + _tag_names(src, ("VERTEX_MAP",))
    return sorted(n for n in set(names) if edit_text.lower() in n.lower())


def _props():
    O, P = bpy.types.Object, bpy.props
    live, rb = dict(update=_live), dict(update=_rebuild)
    # emitter: Emission
    O.b4d_pe_group = P.PointerProperty(name="Group", type=bpy.types.Object, poll=lambda s, o: kind(o) == GROUP, **rb,
                                       description="The Particle Group this emitter fills")
    O.b4d_pe_mode = P.EnumProperty(name="Emission Mode", items=[
        ("CONSTANT", "Constant", "A steady stream: Rate particles every second"),
        ("SHOT", "Shot", "One burst of Count particles on the Start Frame"),
        ("PULSE", "Pulse", "A burst of Count particles every Interval frames from the Start Frame")], default="CONSTANT", **rb)
    O.b4d_pe_rate = P.FloatProperty(name="Rate", default=100.0, min=0.0, soft_max=100000.0,
                                    description="Particles made every second (or every frame)", **live)
    O.b4d_pe_per = P.EnumProperty(name="Rate Per", items=[("FRAME", "Per Frame", "Rate particles every frame"),
                                                          ("SECOND", "Per Second", "Rate particles every second")],
                                  default="SECOND", **rb)
    O.b4d_pe_count = P.IntProperty(name="Count", default=100, min=0, soft_max=100000, description="Particles in each burst", **live)
    O.b4d_pe_interval = P.IntProperty(name="Interval", default=10, min=1, description="Frames between bursts", **live)
    O.b4d_pe_start = P.IntProperty(name="Start Frame", default=0, description="The frame emission starts", **live)
    O.b4d_pe_stop = P.IntProperty(name="Stop Frame", default=0, min=0,
                                  description="The last frame a Constant emitter makes particles (0: it never stops)", **live)
    O.b4d_pe_seed = P.IntProperty(name="Seed", default=0, min=0, description="Change it for another random pattern", **live)
    O.b4d_pe_shape = P.EnumProperty(name="Shape", items=[
        ("RECTANGLE", "Rectangle", "Particles are born anywhere on a flat rectangle"),
        ("CIRCLE", "Circle", "Particles are born anywhere on a flat disc"),
        ("CUBE", "Cube", "Particles are born anywhere inside a box"),
        ("SPHERE", "Sphere", "Particles are born anywhere inside a ball"),
        ("POINT", "Point", "Particles are born at the emitter's centre")], default="RECTANGLE", **rb)
    O.b4d_pe_size = P.FloatVectorProperty(name="Size", size=3, default=(100.0, 100.0, 100.0), min=0.0,
                                          description="The shape's size in cm (X, Y, Z)", **live)
    O.b4d_pe_radius = P.FloatProperty(name="Radius", default=50.0, min=0.0, description="The circle's or ball's radius in cm", **live)
    # emitter: Properties
    O.b4d_pe_life = P.FloatProperty(name="Lifetime", default=0.0, min=0.0,
                                    description="Frames a particle lives (0: it lives forever)", **live)
    O.b4d_pe_life_var = P.FloatProperty(name="Variance", default=0.0, min=0.0,
                                        description="Spread of lifetimes in frames, half each way (50 with 20: 40 to 60)", **live)
    O.b4d_pe_speed = P.FloatProperty(name="Speed", default=100.0, min=0.0, description="How fast particles leave, in cm per second", **live)
    O.b4d_pe_speed_var = P.FloatProperty(name="Variance", default=0.0, min=0.0,
                                         description="Spread of speeds in cm per second, half each way (100 with 50: 75 to 125)", **live)
    O.b4d_pe_direction = P.EnumProperty(name="Direction", items=[
        ("AXIS", "Axis", "Along the emitter's Z axis, spread inside a cone"),
        ("RADIAL", "Radial", "Outward from the emitter's centre"),
        ("RANDOM", "Random", "Every way at random")], default="AXIS", **rb)
    O.b4d_pe_mdir = P.EnumProperty(name="Direction", items=[
        ("NORMAL", "Normal", "Straight out of the surface, spread inside a cone"),
        ("RANDOM", "Random", "Every way at random")], default="NORMAL", **rb)
    O.b4d_pe_object = P.PointerProperty(name="Object", type=bpy.types.Object, poll=lambda s, o: o.type == "MESH" and kind(o) is None,
                                        description="The object particles are made from", **rb)
    O.b4d_pe_source = P.EnumProperty(name="Emit From", items=[
        ("SURFACE", "Surface", "Anywhere on its faces, evenly by area"),
        ("POINTS", "Points", "At its points"),
        ("VOLUME", "Volume", "Anywhere inside it (it must be closed)")], default="SURFACE", **rb)
    O.b4d_pe_restrict = P.StringProperty(name="Restriction", default="", search=_selections, **rb,
                                         description="Only from this Point or Polygon Selection (empty: the whole object)")
    O.b4d_pe_map = P.StringProperty(name="Vertex Map", default="", search=_maps, **rb,
                                    description="Fewer particles where the map is weaker, none where it is 0 (empty: even everywhere)")
    # Spline Emitter
    O.b4d_pe_spline = P.PointerProperty(name="Spline", type=bpy.types.Object, poll=lambda s, o: o.type == "CURVE" and kind(o) is None,
                                        description="The spline particles are made from", **rb)
    O.b4d_pe_ssource = P.EnumProperty(name="Emit From", items=[
        ("ALONG", "Along", "Anywhere along the spline"),
        ("POINTS", "Points", "At its points, the intermediate points too")], default="ALONG", **rb)
    O.b4d_pe_sdist = P.EnumProperty(name="Distribution", items=[
        ("RANDOM", "Random", "Anywhere along it, evenly by length"),
        ("INTERVAL", "Interval", "At spots every Interval along it, taking turns")], default="RANDOM", **rb)
    O.b4d_pe_sinterval = P.FloatProperty(name="Interval", default=10.0, min=0.01, description="The distance between spots, in cm", **live)
    O.b4d_pe_thick = P.FloatProperty(name="Thickness", default=0.0, min=0.0,
                                     description="How far from the spline particles are born, in cm (0: on it)", **live)
    O.b4d_pe_thick_var = P.FloatProperty(name="Thickness Variance", default=0.0, min=0.0,
                                         description="Spread of that distance in cm, half each way", **live)
    O.b4d_pe_sdir = P.EnumProperty(name="Direction", items=[
        ("TANGENT", "Along", "Along the spline, spread inside a cone"),
        ("OUTWARD", "Outward", "Straight away from the spline, spread inside a cone"),
        ("RANDOM", "Random", "Every way at random")], default="OUTWARD", **rb)
    # Collide
    O.b4d_pc_mode = P.EnumProperty(name="Mode", items=[
        ("BOUNCE", "Bounce", "Particles bounce off what they hit"),
        ("KILL", "Kill", "Particles die where they hit")], default="BOUNCE", **rb)
    O.b4d_pc_bounce = P.FloatProperty(name="Bounce", default=50.0, min=0.0, soft_max=100.0, subtype="PERCENTAGE",
                                      description="How much of its speed into the surface a particle keeps, coming back out", **live)
    O.b4d_pc_friction = P.FloatProperty(name="Friction", default=10.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                                        description="How much of its speed along the surface a particle loses when it hits", **live)
    O.b4d_pc_push = P.BoolProperty(name="Push Objects", default=False,
                                   description="Particles push the Rigid Body objects they hit, by their mass and speed", **rb)
    # Kill
    O.b4d_pk_area = P.EnumProperty(name="Area", items=[
        ("EVERYWHERE", "Everywhere", "Every particle it acts on"),
        ("SPHERE", "Sphere", "Only inside a ball around the Kill object"),
        ("BOX", "Box", "Only inside a box around the Kill object")], default="EVERYWHERE", **rb)
    O.b4d_pk_radius = P.FloatProperty(name="Radius", default=50.0, min=0.0, description="The ball's radius in cm", **live)
    O.b4d_pk_size = P.FloatVectorProperty(name="Size", size=3, default=(100.0, 100.0, 100.0), min=0.0,
                                          description="The box's size in cm (X, Y, Z)", **live)
    O.b4d_pk_chance = P.FloatProperty(name="Chance", default=100.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                                      description="How likely a particle is to die each second (100: at once)", **live)
    # Spin
    O.b4d_ps_time = P.FloatProperty(name="Time", default=1.0, min=0.01, unit="TIME_ABSOLUTE",
                                    description="Seconds for one full turn", **live)
    O.b4d_ps_var = P.FloatProperty(name="Variation", default=0.0, min=0.0, max=200.0, subtype="PERCENTAGE",
                                   description="Spread of the speed of turning, half each way (50%: 75% to 125%)", **live)
    O.b4d_ps_friction = P.FloatProperty(name="Friction", default=0.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                                        description="How much of its turning a particle loses each second of its age", **live)
    O.b4d_ps_axis = P.EnumProperty(name="Axis", items=[
        ("RANDOM", "Random", "Each particle about an axis of its own"),
        ("TRAVEL", "Travel", "About the way the particle is going"),
        ("CUSTOM", "Custom", "About the axis set below")], default="RANDOM", **rb)
    O.b4d_ps_vector = P.FloatVectorProperty(name="Axis", size=3, default=(0.0, 0.0, 1.0),
                                            description="The axis particles turn about (X, Y, Z)", **live)
    O.b4d_pc_mass = P.FloatProperty(name="Particle Mass", default=5.0, min=0.0, soft_max=1000.0,
                                    description="Each particle's mass in grams: how hard it pushes what it hits", **live)
    O.b4d_pe_spread = P.FloatProperty(name="Spread", default=0.0, min=0.0, max=math.pi, subtype="ANGLE",
                                      description="The width of the cone particles leave in", **live)
    O.b4d_pe_pradius = P.FloatProperty(name="Radius", default=1.0, min=0.0, description="Each particle's radius in cm", **live)
    O.b4d_pe_pradius_var = P.FloatProperty(name="Variance", default=0.0, min=0.0,
                                           description="Spread of radii in cm, half each way", **live)
    O.b4d_pe_color_mode = P.EnumProperty(name="Color", items=[
        ("CONSTANT", "Constant", "Every particle the Color below"),
        ("RANDOM", "Random", "A random colour for each particle")], default="CONSTANT", **rb)
    O.b4d_pe_color = P.FloatVectorProperty(name="Color", subtype="COLOR", size=3, min=0.0, max=1.0,
                                           default=(0.35, 0.85, 0.35), **live)
    # group
    O.b4d_pg_draw = P.EnumProperty(name="Draw", items=[
        ("DOTS", "Dots", "Every particle as a small dot in the viewport; renders still use its radius"),
        ("RADIUS", "Draw Radius", "Every particle as a ball of its own radius")], default="DOTS", **rb)
    O.b4d_pg_render = P.EnumProperty(name="Render", items=[
        ("SOLID", "Solid", "Every particle a solid ball"),
        ("SOFT", "Soft", "Every particle a soft ball: solid in the middle, fading to clear at its edge"),
        ("GLOW", "Glow", "Every particle a soft ball that gives off its own light"),
        ("VOLUME", "Volume", "The particles become one cloud, as smoke: each fades from its middle to its edge")],
        default="SOLID", update=_material)
    O.b4d_pg_density = P.FloatProperty(name="Density", default=5.0, min=0.0, soft_max=100.0,
                                       description="How thick the cloud is", **live)
    O.b4d_pg_vol_size = P.FloatProperty(name="Size", default=300.0, min=1.0, soft_max=2000.0, subtype="PERCENTAGE",
                                        description="Each particle's puff of smoke, as a share of its radius", **live)
    O.b4d_pg_vol_grow = P.FloatProperty(name="Grow", default=150.0, min=0.0, soft_max=1000.0, subtype="PERCENTAGE",
                                        description="How much each puff spreads over its life: 100% doubles its radius by the end", **live)
    O.b4d_pg_voxel = P.FloatProperty(name="Voxel Size", default=2.0, min=0.05, soft_max=20.0,
                                     description="The cloud's detail, in cm: smaller is finer and slower to render", **live)
    O.b4d_pg_noise = P.FloatProperty(name="Noise", default=60.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                                     description="How much a swirling noise breaks the cloud into wisps", **live)
    O.b4d_pg_noise_scale = P.FloatProperty(name="Noise Scale", default=20.0, min=0.1, soft_max=500.0,
                                           description="The size of the wisps, in cm", **live)
    O.b4d_pg_vol_view = P.BoolProperty(name="Show in Viewport", default=False, update=_live,
                                       description="Show the cloud in the viewport too (slower); off, the viewport shows the particles")
    O.b4d_pg_falloff = P.FloatProperty(name="Falloff", default=2.0, min=0.05, soft_max=10.0,
                                       description="How quickly a soft particle fades toward its edge: higher is a smaller, "
                                                   "softer core, lower holds it solid nearly to the edge", **live)
    O.b4d_pg_opacity = P.FloatProperty(name="Opacity", default=100.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                                       description="How solid a soft particle is at its middle", **live)
    O.b4d_pg_glow = P.FloatProperty(name="Glow", default=2.0, min=0.0, soft_max=50.0,
                                    description="How bright glowing particles are", **live)
    O.b4d_pg_dot = P.FloatProperty(name="Dot Size", default=0.5, min=0.01, soft_max=5.0,
                                   description="How big the dots are in the viewport, in cm", **live)
    # forces
    O.b4d_pf_accel = P.FloatProperty(name="Acceleration", default=981.0, description="How hard it pulls, in cm per second per second", **live)
    O.b4d_pf_strength = P.FloatProperty(name="Strength", default=100.0, description="How hard it pushes, in cm per second per second", **live)
    O.b4d_pf_wind = P.FloatProperty(name="Wind Speed", default=200.0, description="How fast the wind blows, in cm per second", **live)
    O.b4d_pf_response = P.FloatProperty(name="Response", default=50.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                                        description="How quickly particles take on the wind's speed: the share of the difference each second", **live)
    O.b4d_pf_limit = P.FloatProperty(name="Speed Limit", default=0.0, min=0.0,
                                     description="The fastest it lets particles go, in cm per second (0: no limit)", **live)
    O.b4d_pf_scale = P.FloatProperty(name="Scale", default=100.0, min=0.01, description="The size of the swirls, in cm", **live)
    O.b4d_pf_frequency = P.FloatProperty(name="Frequency", default=1.0, min=0.0, description="How fast the swirls change over time", **live)
    O.b4d_pf_friction = P.FloatProperty(name="Friction", default=50.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                                        description="How much of its speed a particle loses every second", **live)
    # mappers
    O.b4d_pm_mode = P.EnumProperty(name="Mode", items=[
        ("AGE", "Age %", "From the gradient's left end at birth to its right end at the end of the lifetime"),
        ("SPEED", "Speed", "From the left end when still to the right end at Maximum Speed")], default="AGE", **rb)
    O.b4d_pm_max_speed = P.FloatProperty(name="Maximum Speed", default=500.0, min=0.0,
                                         description="The speed (cm per second) that takes the gradient's right end", **live)
    O.b4d_pm_strength = P.FloatProperty(name="Strength", default=100.0, min=0.0, max=100.0, subtype="PERCENTAGE",
                                        description="How much the mapper replaces what the particles had", **live)
    O.b4d_pm_into_color = P.BoolProperty(name="Color", default=True, description="The gradient sets the particles' colour", **rb)
    O.b4d_pm_into_lum = P.BoolProperty(name="Luminance", default=False,
                                       description="The gradient's brightness sets how much light the particles give off", **rb)
    O.b4d_pm_lum = P.FloatProperty(name="Luminance", default=5.0, min=0.0, soft_max=100.0,
                                   description="The light a particle gives off where the gradient is at its brightest", **live)
    O.b4d_pm_target = P.EnumProperty(name="Parameter", items=[
        ("RADIUS", "Radius", "The particles' size, as a share of the radius they were born with"),
        ("LUMINANCE", "Luminance", "How much light the particles give off"),
        ("OPACITY", "Opacity", "How solid the particles are: 0% is invisible"),
        ("SPEED", "Speed", "How fast the particles go (cm per second); they keep their direction")],
        default="RADIUS", update=_target)
    O.b4d_pm_lower = P.FloatProperty(name="Lower", default=100.0, description="The value where the curve is at its bottom", **live)
    O.b4d_pm_upper = P.FloatProperty(name="Upper", default=300.0, description="The value where the curve is at its top", **live)


PROPS = ("b4d_pe_group", "b4d_pe_mode", "b4d_pe_rate", "b4d_pe_per", "b4d_pf_friction", "b4d_pe_count", "b4d_pe_interval", "b4d_pe_start", "b4d_pe_stop",
         "b4d_pe_seed", "b4d_pe_shape", "b4d_pe_size", "b4d_pe_radius", "b4d_pe_life", "b4d_pe_life_var", "b4d_pe_speed",
         "b4d_pe_speed_var", "b4d_pe_direction", "b4d_pe_spread", "b4d_pe_pradius", "b4d_pe_pradius_var",
         "b4d_pe_color_mode", "b4d_pe_color", "b4d_pg_draw", "b4d_pg_dot", "b4d_pg_render", "b4d_pg_falloff", "b4d_pg_opacity", "b4d_pg_glow",
         "b4d_pg_density", "b4d_pg_vol_size", "b4d_pg_vol_grow", "b4d_pg_voxel", "b4d_pg_noise", "b4d_pg_noise_scale", "b4d_pg_vol_view", "b4d_pf_accel", "b4d_pf_strength", "b4d_pf_wind", "b4d_pf_response", "b4d_pf_limit",
         "b4d_pf_scale", "b4d_pf_frequency", "b4d_pm_mode", "b4d_pm_max_speed", "b4d_pm_strength",
         "b4d_pm_into_color", "b4d_pm_into_lum", "b4d_pm_lum", "b4d_pm_target", "b4d_pm_lower", "b4d_pm_upper",
         "b4d_pe_mdir", "b4d_pe_object", "b4d_pe_source", "b4d_pe_restrict", "b4d_pe_map", "b4d_pe_spline", "b4d_pe_ssource",
         "b4d_pe_sdist", "b4d_pe_sinterval", "b4d_pe_thick", "b4d_pe_thick_var", "b4d_pe_sdir", "b4d_pc_mode", "b4d_pc_bounce", "b4d_pc_friction", "b4d_pc_push", "b4d_pc_mass",
         "b4d_pk_area", "b4d_pk_radius", "b4d_pk_size", "b4d_pk_chance", "b4d_ps_time", "b4d_ps_var", "b4d_ps_friction",
         "b4d_ps_axis", "b4d_ps_vector")


# --- the stages of a group -----------------------------------------------------------------------------------------

def groups(scene):
    return [o for o in scene.objects if kind(o) == GROUP] if scene is not None else []


def _om_walk(scene):
    """Every object, depth first in Object Manager order: the order stages run in."""
    from .managers import om_key
    kids = {}
    for o in scene.objects:
        kids.setdefault(o.parent, []).append(o)
    out = []

    def walk(parent):
        for o in sorted(kids.get(parent, []), key=om_key):
            if o.get("b4d_internal"):
                continue
            out.append(o)
            walk(o)
    walk(None)
    return out


def _owner_group(ob):
    p = ob.parent
    while p is not None:
        if kind(p) == GROUP:
            return p
        p = p.parent
    return None


def stages_of(group, scene):
    """[(kind, object)] that act on group, in Object Manager order: its emitters, and the forces and mappers at the
    top level or under it."""
    out = []
    for o in _om_walk(scene):
        k = kind(o)
        if k is None or k == GROUP or not enabled(o):
            continue
        if k in EMITTERS:
            if o.b4d_pe_group == group:
                out.append((k, o))
        else:
            owner = _owner_group(o)
            if owner is None or owner == group:
                out.append((k, o))
    return out


def _signature(group, stages):
    sig = [f"draw:{group.b4d_pg_draw}"]
    for k, o in stages:
        extra = ""
        if k == EMITTER:
            extra = f"{o.b4d_pe_mode}:{o.b4d_pe_per}:{o.b4d_pe_shape}:{o.b4d_pe_direction}:{o.b4d_pe_color_mode}"
        elif k == MESH_EMITTER:
            src = o.b4d_pe_object
            extra = (f"{o.b4d_pe_mode}:{o.b4d_pe_per}:{o.b4d_pe_source}:{o.b4d_pe_mdir}:{o.b4d_pe_color_mode}:"
                     f"{src.name if src else ''}:{o.b4d_pe_restrict}:{o.b4d_pe_map}")
        elif k == SPLINE_EMITTER:
            src = o.b4d_pe_spline
            extra = (f"{o.b4d_pe_mode}:{o.b4d_pe_per}:{o.b4d_pe_ssource}:{o.b4d_pe_sdist}:{o.b4d_pe_sdir}:{o.b4d_pe_color_mode}:"
                     f"{src.name if src else ''}")
        elif k == "pt_collide":
            extra = f"{o.b4d_pc_mode}:{o.b4d_pc_push}:" + ",".join(
                f"{c.name}{'+' if pn.pushable(c) else ''}" for c in pn.colliders(group.users_scene[0] if group.users_scene else bpy.context.scene))
        elif k == "pt_kill":
            extra = o.b4d_pk_area
        if k in FORCES:
            from . import moclone_fx
            extra += "|" + ",".join(f"{f.obj.name}:{f.obj['b4d_type']}" for _i, f in moclone_fx.fields_of(o))
        elif k == "pt_spin":
            extra = o.b4d_ps_axis
        elif k == "pt_colormapper":
            extra = f"{o.b4d_pm_mode}:{o.b4d_pm_into_color}:{o.b4d_pm_into_lum}"
        elif k == "pt_datamapper":
            extra = f"{o.b4d_pm_mode}:{o.b4d_pm_target}"
        sig.append(f"{k}:{o.name}:{extra}")
    return sig


def rebuild(group, scene):
    stages = stages_of(group, scene)
    mod = group.modifiers.get(MOD)
    if mod is None:
        mod = group.modifiers.new(MOD, "NODES")
    mod.node_group = pn.build(group, stages, scene)
    group["b4d_pt_sig"] = _signature(group, stages)
    for name in group.get("b4d_push_bodies", []):      # the fields exist before the bodies start moving
        if scene.objects.get(name) is not None:
            _push_field(scene, scene.objects[name])
    group.update_tag()


_busy = [False]


def sync(scene):
    if _busy[0] or scene is None:
        return
    _busy[0] = True
    try:
        for g in groups(scene):
            mod = g.modifiers.get(MOD)
            stages = stages_of(g, scene)
            if (mod is None or mod.node_group is None or mod.node_group.get("b4d_owner") != g.name
                    or list(g.get("b4d_pt_sig", [])) != _signature(g, stages)):
                rebuild(g, scene)
    finally:
        _busy[0] = False


@bpy.app.handlers.persistent
def _on_update(scene, depsgraph=None):
    sync(scene)


# --- particles push Rigid Bodies ---------------------------------------------------------------------------------
# Blender's rigid bodies take outside forces only from force fields, at their centre. Each pushed body gets a hidden
# Wind field of its own, kept on its centre and reaching no further than 1 cm; before every frame it is set to the push
# the particles gave the body in the frame before (impulse J over one frame is a force J * fps; a field's Strength
# reaches a rigid body as Strength / fps newtons, measured in Blender 5.2).

PUSH = "Blenda Push"


def _new_field(scene):
    """A Wind field object. (Only Blender's own operator gives an object its force field settings; it selects what it
    makes, so the selection is put back.)"""
    vl = bpy.context.view_layer if bpy.context.scene == scene else scene.view_layers[0]
    active, sel = vl.objects.active, [o for o in vl.objects if o.select_get(view_layer=vl)]
    with bpy.context.temp_override(scene=scene, view_layer=vl):
        bpy.ops.object.effector_add(type="WIND", location=(0.0, 0.0, 0.0))
    f = vl.objects.active
    for c in list(f.users_collection):
        c.objects.unlink(f)
    scene.collection.objects.link(f)
    f.select_set(False, view_layer=vl)
    for o in sel:
        o.select_set(True, view_layer=vl)
    vl.objects.active = active
    return f


def _push_field(scene, body):
    name = f"{PUSH} [{body.name}]"
    f = bpy.data.objects.get(name)
    if f is None:
        f = _new_field(scene)
        f.name = name
        f.empty_display_size = 0.01
        f["b4d_internal"] = True
        f.field.type = "WIND"
        f.field.shape = "POINT"
        f.field.flow = 0.0
        f.field.use_max_distance = True
        f.field.distance_max = 0.01
        f.hide_set(True)                               # out of sight (hide_viewport would switch the field off)
        f.hide_render = True
        f.hide_select = True
    elif name not in scene.collection.objects and not f.users_collection:
        scene.collection.objects.link(f)
    f["b4d_push_body"] = body.name
    return f


@bpy.app.handlers.persistent
def _push_bodies(scene, depsgraph=None):
    """Before a frame is worked out: every pushed body's field gets last frame's push."""
    if scene.rigidbody_world is None:
        return
    pushes = {}
    dg = bpy.context.evaluated_depsgraph_get()
    for g in groups(scene):
        names = list(g.get("b4d_push_bodies", []))
        if not names:
            continue
        mesh = g.evaluated_get(dg).data
        a = mesh.attributes.get("b4d_push") if mesh is not None else None
        if a is None or len(a.data) != len(names):
            continue
        for name, d in zip(names, a.data):
            j = pushes.setdefault(name, [0.0, 0.0, 0.0])
            for k in range(3):
                j[k] += d.vector[k]
    fps = scene.render.fps / scene.render.fps_base
    from mathutils import Vector
    for f in [o for o in scene.objects if o.get("b4d_push_body")]:
        if f["b4d_push_body"] not in pushes:
            f.field.strength = 0.0
    for name, j in pushes.items():
        body = scene.objects.get(name)
        if body is None:
            continue
        f = _push_field(scene, body)
        jv = Vector(j)
        f.location = body.evaluated_get(dg).matrix_world.translation
        if jv.length < 1e-12:
            f.field.strength = 0.0
            continue
        f.rotation_euler = jv.normalized().to_track_quat("Z", "Y").to_euler()
        f.field.strength = jv.length * fps * fps


# --- creating ------------------------------------------------------------------------------------------------------

def _new_empty(context, k, size=0.5):
    from .primitives import tidy_name
    ob = bpy.data.objects.new(LABELS[k], None)
    ob.empty_display_type = "PLAIN_AXES"
    ob.empty_display_size = 0.0001 if k == EMITTER else size     # the emitter draws its own shape (draw handler)
    ob["b4d_type"] = k
    context.collection.objects.link(ob)
    tidy_name(ob)
    return ob


def make_group(context):
    from .primitives import tidy_name
    ob = bpy.data.objects.new(LABELS[GROUP], bpy.data.meshes.new(LABELS[GROUP]))
    ob["b4d_type"] = GROUP
    context.collection.objects.link(ob)
    tidy_name(ob)
    rebuild(ob, context.scene)
    return ob


def create(context, k):
    picked = context.view_layer.objects.active
    if k == GROUP:
        ob = make_group(context)
    else:
        ob = _new_empty(context, k)
        ob.location = context.scene.cursor.location
    if k in EMITTERS:
        g = next(iter(groups(context.scene)), None) or make_group(context)
        ob.b4d_pe_group = g
        if k == MESH_EMITTER and picked is not None and picked.type == "MESH" and kind(picked) is None and picked.select_get():
            ob.b4d_pe_object = picked                  # made with an object selected: emit from it
            ob.location = picked.matrix_world.translation
        if k == SPLINE_EMITTER and picked is not None and picked.type == "CURVE" and kind(picked) is None and picked.select_get():
            ob.b4d_pe_spline = picked
            ob.location = picked.matrix_world.translation
    elif k != GROUP:
        sel = context.view_layer.objects.active
        if sel is not None and kind(sel) == GROUP and sel.select_get():        # made with a group selected: only that group
            from . import managers
            managers.place([ob], sel, scene=context.scene)
    sync(context.scene)
    return ob


# --- Attribute Manager pages -------------------------------------------------------------------------------------

def _seg(c, ob, prop, text):
    """A label and the property's choices as side-by-side buttons."""
    r = c.split(factor=0.4, align=True)
    lab = r.row(); lab.alignment = "RIGHT"; lab.label(text=text)
    b = r.row(align=True)
    b.use_property_split = False                         # (split would repeat the property's name before the buttons)
    b.prop(ob, prop, expand=True)


def _section(c, ob, key, text):
    """A heading that folds its rows away (kept per object)."""
    open_ = ob.get(f"_b4d_pt_open_{key}", True)
    r = c.row()
    op = r.operator("blenda4d.pt_fold", text=text, icon="DOWNARROW_HLT" if open_ else "RIGHTARROW", emboss=False)
    op.owner, op.key = ob.name, key
    return open_


class BLENDA4D_OT_pt_fold(bpy.types.Operator):
    """Show or hide this section's settings"""
    bl_idname = "blenda4d.pt_fold"
    bl_label = "Fold"
    owner: bpy.props.StringProperty()
    key: bpy.props.StringProperty()

    def execute(self, context):
        ob = bpy.data.objects.get(self.owner)
        if ob is not None:
            ob[f"_b4d_pt_open_{self.key}"] = not ob.get(f"_b4d_pt_open_{self.key}", True)
        return {"FINISHED"}


class BLENDA4D_OT_pt_create_group(bpy.types.Operator):
    """Make a new Particle Group and link this emitter to it"""
    bl_idname = "blenda4d.pt_create_group"
    bl_label = "Create Group"
    bl_options = {"REGISTER", "UNDO"}
    owner: bpy.props.StringProperty()

    def execute(self, context):
        e = bpy.data.objects.get(self.owner)
        if e is None:
            return {"CANCELLED"}
        e.b4d_pe_group = make_group(context)
        sync(context.scene)
        return {"FINISHED"}


def page_emission(col, ob):
    c = col.column()
    if kind(ob) == MESH_EMITTER:
        c.prop(ob, "b4d_pe_object")
        _seg(c, ob, "b4d_pe_source", "Emit From")
        if ob.b4d_pe_object is None:
            _wrapped(c, "Pick the object to emit from (or select it before making the Mesh Emitter)")
        elif ob.b4d_pe_source != "VOLUME":
            c.prop(ob, "b4d_pe_restrict", icon="FACESEL")
            c.prop(ob, "b4d_pe_map", icon="GROUP_VERTEX")
    elif kind(ob) == SPLINE_EMITTER:
        c.prop(ob, "b4d_pe_spline")
        _seg(c, ob, "b4d_pe_ssource", "Emit From")
        if ob.b4d_pe_ssource == "ALONG":
            _seg(c, ob, "b4d_pe_sdist", "Distribution")
            if ob.b4d_pe_sdist == "INTERVAL":
                c.prop(ob, "b4d_pe_sinterval")
        r = c.column(align=True); r.prop(ob, "b4d_pe_thick"); r.prop(ob, "b4d_pe_thick_var")
        if ob.b4d_pe_spline is None:
            _wrapped(c, "Pick the spline to emit from (or select it before making the Spline Emitter)")
    else:
        c.prop(ob, "b4d_pe_shape")
    if kind(ob) in (MESH_EMITTER, SPLINE_EMITTER):
        pass
    elif ob.b4d_pe_shape in ("RECTANGLE", "CUBE"):
        s = c.column(align=True)
        for i, a in enumerate("XYZ"):
            if ob.b4d_pe_shape == "RECTANGLE" and a == "Z":
                continue
            s.prop(ob, "b4d_pe_size", index=i, text=f"Size . {a}")
    elif ob.b4d_pe_shape in ("CIRCLE", "SPHERE"):
        c.prop(ob, "b4d_pe_radius")
    c.separator()
    c.prop(ob, "b4d_pe_start")
    _seg(c, ob, "b4d_pe_mode", "Emission Mode")
    if ob.b4d_pe_mode == "CONSTANT":
        c.prop(ob, "b4d_pe_rate")
        _seg(c, ob, "b4d_pe_per", "")
        c.prop(ob, "b4d_pe_stop")
    else:
        c.prop(ob, "b4d_pe_count")
    if ob.b4d_pe_mode == "PULSE":
        c.prop(ob, "b4d_pe_interval")
    c.prop(ob, "b4d_pe_seed")


def page_properties(col, ob):
    c = col.column()
    if _section(c, ob, "group", "Group"):
        r = c.row(align=True)
        r.prop(ob, "b4d_pe_group")
        r.operator("blenda4d.pt_create_group", text="", icon="ADD").owner = ob.name
        if not ob.b4d_pe_group:
            c.label(text="Link a Particle Group: without one nothing is made", icon="INFO")
    if _section(c, ob, "life", "Lifetime"):
        r = c.column(align=True); r.prop(ob, "b4d_pe_life"); r.prop(ob, "b4d_pe_life_var", text="Lifetime Variance")
    if _section(c, ob, "vel", "Velocity"):
        r = c.column(align=True); r.prop(ob, "b4d_pe_speed"); r.prop(ob, "b4d_pe_speed_var", text="Speed Variance")
        if kind(ob) == MESH_EMITTER:
            c.prop(ob, "b4d_pe_mdir")
            if ob.b4d_pe_mdir == "NORMAL":
                c.prop(ob, "b4d_pe_spread")
        elif kind(ob) == SPLINE_EMITTER:
            c.prop(ob, "b4d_pe_sdir")
            if ob.b4d_pe_sdir != "RANDOM":
                c.prop(ob, "b4d_pe_spread")
        else:
            c.prop(ob, "b4d_pe_direction")
            if ob.b4d_pe_direction == "AXIS":
                c.prop(ob, "b4d_pe_spread")
    if _section(c, ob, "color", "Color"):
        _seg(c, ob, "b4d_pe_color_mode", "Sample Mode")
        if ob.b4d_pe_color_mode == "CONSTANT":
            c.prop(ob, "b4d_pe_color")
    if _section(c, ob, "radius", "Radius"):
        r = c.column(align=True); r.prop(ob, "b4d_pe_pradius"); r.prop(ob, "b4d_pe_pradius_var")


def page_render(col, ob):
    c = col.column()
    _seg(c, ob, "b4d_pg_render", "Render")
    if ob.b4d_pg_render == "VOLUME":
        c.prop(ob, "b4d_pg_density"); c.prop(ob, "b4d_pg_vol_size"); c.prop(ob, "b4d_pg_vol_grow"); c.prop(ob, "b4d_pg_falloff")
        c.prop(ob, "b4d_pg_noise"); c.prop(ob, "b4d_pg_noise_scale"); c.prop(ob, "b4d_pg_voxel")
        c.prop(ob, "b4d_pg_vol_view")
    elif ob.b4d_pg_render != "SOLID":
        c.prop(ob, "b4d_pg_falloff"); c.prop(ob, "b4d_pg_opacity")
    if ob.b4d_pg_render == "GLOW":
        c.prop(ob, "b4d_pg_glow")
    _wrapped(c, "Each particle's colour is the Color attribute: any material can read it")


def page_group(col, ob):
    c = col.column()
    c.prop(ob, "b4d_pg_draw")
    if ob.b4d_pg_draw == "DOTS":
        c.prop(ob, "b4d_pg_dot")
    n = count(ob)
    c.label(text=f"Particles now: {n:,}", icon="PARTICLE_POINT")
    emitters = [o.name for k, o in stages_of(ob, bpy.context.scene) if k in EMITTERS]
    if not emitters:
        c.label(text="No emitter is linked to this group", icon="INFO")


def count(group):
    try:
        dg = bpy.context.evaluated_depsgraph_get()
        pc = group.evaluated_get(dg).evaluated_geometry().pointcloud
        return len(pc.points) if pc is not None else 0
    except Exception:
        return 0


def page_gravity(col, ob):
    col.column().prop(ob, "b4d_pf_accel")


def page_wind(col, ob):
    c = col.column(); c.prop(ob, "b4d_pf_wind"); c.prop(ob, "b4d_pf_response")


def page_rotation(col, ob):
    col.column().prop(ob, "b4d_pf_strength")


def page_attractor(col, ob):
    c = col.column(); c.prop(ob, "b4d_pf_strength"); c.prop(ob, "b4d_pf_limit")
    _wrapped(c, "A negative Strength pushes particles away")


def page_fieldforce(col, ob):
    col.column().prop(ob, "b4d_pf_strength")
    if not len(ob.b4d_field_list):
        _wrapped(col, "Add fields on the Fields tab: it pushes only where they reach")


def page_force_fields(col, ob):
    from . import moclone_fx_ui
    moclone_fx_ui.page_fields(col, ob)
    _wrapped(col, "Works only where its fields reach, as strongly as they say; with none, everywhere")


def page_friction(col, ob):
    col.column().prop(ob, "b4d_pf_friction")


def page_turbulence(col, ob):
    c = col.column()
    c.prop(ob, "b4d_pf_strength"); c.prop(ob, "b4d_pf_scale"); c.prop(ob, "b4d_pf_frequency")


def _wrapped(col, text, icon="INFO", width=44):
    import textwrap
    for i, line in enumerate(textwrap.wrap(text, width)):
        col.label(text=line, icon=icon if i == 0 else "BLANK1")


def _map_source(c, ob):
    c.prop(ob, "b4d_pm_mode", text="Source")
    if ob.b4d_pm_mode == "SPEED":
        c.prop(ob, "b4d_pm_max_speed")


def page_colormapper(col, ob):
    c = col.column()
    _map_source(c, ob)
    r = c.split(factor=0.4, align=True)
    lab = r.row(); lab.alignment = "RIGHT"; lab.label(text="Map Into")
    b = r.row(align=True); b.use_property_split = False
    b.prop(ob, "b4d_pm_into_color", toggle=True); b.prop(ob, "b4d_pm_into_lum", toggle=True)
    if ob.b4d_pm_into_lum:
        c.prop(ob, "b4d_pm_lum")
    c.prop(ob, "b4d_pm_strength")
    g = bpy.data.node_groups.get(ob.get("b4d_ramp", ""))
    node = g.nodes.get("Gradient") if g is not None else None
    if node is not None:
        c.label(text="Gradient")
        c.template_color_ramp(node, "color_ramp", expand=True)


UNITS = {"RADIUS": "%", "LUMINANCE": "", "OPACITY": "%", "SPEED": " cm/s"}


def page_datamapper(col, ob):
    c = col.column()
    _seg(c, ob, "b4d_pm_target", "Parameter")
    _map_source(c, ob)
    u = UNITS[ob.b4d_pm_target]
    c.prop(ob, "b4d_pm_lower", text=f"Lower{' (' + u.strip() + ')' if u else ''}")
    c.prop(ob, "b4d_pm_upper", text=f"Upper{' (' + u.strip() + ')' if u else ''}")
    c.prop(ob, "b4d_pm_strength")
    g = bpy.data.node_groups.get(ob.get("b4d_curve", ""))
    node = g.nodes.get("Curve") if g is not None else None
    if node is not None:
        c.label(text="Curve: " + ("birth to end of life" if ob.b4d_pm_mode == "AGE" else "still to Maximum Speed"))
        c.template_curve_mapping(node, "mapping")


def page_collide(col, ob):
    c = col.column()
    _seg(c, ob, "b4d_pc_mode", "Mode")
    if ob.b4d_pc_mode == "BOUNCE":
        c.prop(ob, "b4d_pc_bounce"); c.prop(ob, "b4d_pc_friction")
    c.prop(ob, "b4d_pc_push")
    if ob.b4d_pc_push:
        c.prop(ob, "b4d_pc_mass")
    hits = pn.colliders(bpy.context.scene)
    c.separator()
    if hits:
        _wrapped(c, "Hits: " + ", ".join(o.name for o in hits), icon="MOD_PHYSICS")
        moved = [o.name for o in hits if pn.pushable(o)]
        if ob.b4d_pc_push:
            _wrapped(c, ("Pushes: " + ", ".join(moved)) if moved else
                     "Nothing to push: only objects with a Rigid Body tag move", icon="FORCE_WIND")
    else:
        _wrapped(c, "Nothing to hit yet: give an object a Collider Body tag (Simulation tags)")


def page_kill(col, ob):
    c = col.column()
    c.prop(ob, "b4d_pk_area")
    if ob.b4d_pk_area == "SPHERE":
        c.prop(ob, "b4d_pk_radius")
    elif ob.b4d_pk_area == "BOX":
        s = c.column(align=True)
        for i, a in enumerate("XYZ"):
            s.prop(ob, "b4d_pk_size", index=i, text=f"Size . {a}")
    c.prop(ob, "b4d_pk_chance")


def page_spin(col, ob):
    c = col.column()
    r = c.column(align=True); r.prop(ob, "b4d_ps_time"); r.prop(ob, "b4d_ps_var")
    c.prop(ob, "b4d_ps_friction")
    _seg(c, ob, "b4d_ps_axis", "Axis")
    if ob.b4d_ps_axis == "CUSTOM":
        s = c.column(align=True)
        for i, a in enumerate("XYZ"):
            s.prop(ob, "b4d_ps_vector", index=i, text=f"Axis . {a}")
    _wrapped(c, "Turns each particle's rotation: clones and objects placed on the particles show it")


def _scope_hint(col, ob):
    owner = _owner_group(ob)
    _wrapped(col, f"Acts on {owner.name} only" if owner else "Acts on every Particle Group (put it under one to limit it)")


def _with_scope(page):
    def p(col, ob):
        page(col, ob)
        col.separator()
        _scope_hint(col, ob)
    return p


# --- viewport: the emitter's shape and its direction ---------------------------------------------------------------

def emitter_lines(ob):
    """Line pairs for the emitter's shape and an arrow along its emission axis, in Blender space."""
    m = ob.matrix_world
    cm = 0.01
    shape = ob.b4d_pe_shape
    out = []

    def ring(r, plane="XZ", n=48):
        pts = []
        for i in range(n + 1):
            a = 2 * math.pi * i / n
            c, s = math.cos(a) * r, math.sin(a) * r
            pts.append(m @ Vector({"XZ": (c, 0, s), "XY": (c, s, 0), "YZ": (0, c, s)}[plane]))
        return [(pts[i], pts[i + 1]) for i in range(n)]
    if shape == "RECTANGLE":
        hx, hz = ob.b4d_pe_size[0] * cm / 2, ob.b4d_pe_size[1] * cm / 2
        c = [Vector((-hx, 0, -hz)), Vector((hx, 0, -hz)), Vector((hx, 0, hz)), Vector((-hx, 0, hz))]
        out += [(m @ c[i], m @ c[(i + 1) % 4]) for i in range(4)]
        length = max(hx, hz)
    elif shape == "CUBE":
        hx, hy, hz = ob.b4d_pe_size[0] * cm / 2, ob.b4d_pe_size[2] * cm / 2, ob.b4d_pe_size[1] * cm / 2
        c = [Vector((x, y, z)) for x in (-hx, hx) for y in (-hy, hy) for z in (-hz, hz)]
        e = [(0, 1), (2, 3), (4, 5), (6, 7), (0, 2), (1, 3), (4, 6), (5, 7), (0, 4), (1, 5), (2, 6), (3, 7)]
        out += [(m @ c[a], m @ c[b]) for a, b in e]
        length = max(hx, hz)
    elif shape in ("CIRCLE", "SPHERE"):
        r = ob.b4d_pe_radius * cm
        out += ring(r)
        if shape == "SPHERE":
            out += ring(r, "XY") + ring(r, "YZ")
        length = r
    else:
        length = 0.25
    length = max(length, 0.25)
    tip = Vector((0, length, 0))
    out += [(m @ Vector((0, 0, 0)), m @ tip), (m @ tip, m @ Vector((0.06, length - 0.12, 0))),
            (m @ tip, m @ Vector((-0.06, length - 0.12, 0)))]
    return out


def kill_lines(ob):
    """Line pairs for the Kill object's ball or box."""
    m, cm = ob.matrix_world, 0.01
    if ob.b4d_pk_area == "SPHERE":
        r, out = ob.b4d_pk_radius * cm, []
        for plane in ("XZ", "XY", "YZ"):
            pts = []
            for i in range(49):
                a = 2 * math.pi * i / 48
                c, s = math.cos(a) * r, math.sin(a) * r
                pts.append(m @ Vector({"XZ": (c, 0, s), "XY": (c, s, 0), "YZ": (0, c, s)}[plane]))
            out += [(pts[i], pts[i + 1]) for i in range(48)]
        return out
    if ob.b4d_pk_area == "BOX":
        hx, hy, hz = ob.b4d_pk_size[0] * cm / 2, ob.b4d_pk_size[2] * cm / 2, ob.b4d_pk_size[1] * cm / 2
        c = [Vector((x, y, z)) for x in (-hx, hx) for y in (-hy, hy) for z in (-hz, hz)]
        e = [(0, 1), (2, 3), (4, 5), (6, 7), (0, 2), (1, 3), (4, 6), (5, 7), (0, 4), (1, 5), (2, 6), (3, 7)]
        return [(m @ c[a], m @ c[b]) for a, b in e]
    return []


def force_lines(ob):
    """Wind and Field Force: an arrow along their Z (shown); Rotation: a ring round its Y with a heading tick."""
    m, k = ob.matrix_world, kind(ob)
    if k in ("pt_wind", "pt_fieldforce"):
        L = 0.6
        tip = Vector((0, L, 0))
        out = [(m @ Vector((0, 0, 0)), m @ tip)]
        for s in (-1, 1):
            out += [(m @ tip, m @ Vector((0.08 * s, L - 0.15, 0))), (m @ tip, m @ Vector((0, L - 0.15, 0.08 * s)))]
        if k == "pt_wind":
            for z in (-0.12, 0.12):
                out.append((m @ Vector((0, 0.1, z)), m @ Vector((0, 0.45, z))))
        return out
    if k == "pt_rotation":
        r, out, pts = 0.4, [], []
        for i in range(41):
            a = 2 * math.pi * i / 40
            pts.append(m @ Vector((math.cos(a) * r, math.sin(a) * r, 0)))
        out += [(pts[i], pts[i + 1]) for i in range(40)]
        tip = m @ Vector((r, 0, 0))
        out += [(tip, m @ Vector((r - 0.07, -0.09, 0))), (tip, m @ Vector((r + 0.07, -0.09, 0))),
                (m @ Vector((0, 0, -0.3)), m @ Vector((0, 0, 0.3)))]
        return out
    return []


def _lines(o):
    k = kind(o)
    return emitter_lines(o) if k == EMITTER else kill_lines(o) if k == "pt_kill" else force_lines(o)


DRAWN = (EMITTER, "pt_kill", "pt_wind", "pt_fieldforce", "pt_rotation")


def outlines(context):
    return [(o, _lines(o)) for o in context.view_layer.objects if kind(o) in DRAWN and o.visible_get()]


_handle = None
LINE = (0.95, 0.75, 0.3, 0.9)
LINE_SEL = (1.0, 0.6, 0.1, 1.0)


def _draw():
    ctx = bpy.context
    try:
        objs = [o for o in ctx.view_layer.objects if kind(o) in DRAWN and o.visible_get()]
    except Exception:
        return
    if not objs:
        return
    sh = gpu.shader.from_builtin("POLYLINE_UNIFORM_COLOR")
    sh.uniform_float("viewportSize", (ctx.region.width, ctx.region.height))
    gpu.state.blend_set("ALPHA")
    for o in objs:
        sel = o.select_get()
        sh.uniform_float("color", LINE_SEL if sel else LINE)
        sh.uniform_float("lineWidth", 1.5 if sel else 1.0)
        coords = [p for pair in _lines(o) for p in pair]
        if not coords:
            continue
        batch_for_shader(sh, "LINES", {"pos": coords}).draw(sh)
    gpu.state.blend_set("NONE")


# --- registration ------------------------------------------------------------------------------------------------

classes = (BLENDA4D_OT_pt_fold, BLENDA4D_OT_pt_create_group)


def _force(page):
    return ([("FORCE", "Force"), ("FIELDS", "Fields")], {"FORCE": _with_scope(page), "FIELDS": page_force_fields})


def register():
    global _handle
    for c in classes:
        bpy.utils.register_class(c)
    _props()
    pages = {"pt_emitter": ([("EMISSION", "Emission"), ("PROPERTIES", "Properties")],
                            {"EMISSION": page_emission, "PROPERTIES": page_properties}),
             "pt_meshemitter": ([("EMISSION", "Emission"), ("PROPERTIES", "Properties")],
                                {"EMISSION": page_emission, "PROPERTIES": page_properties}),
             "pt_splineemitter": ([("EMISSION", "Emission"), ("PROPERTIES", "Properties")],
                                  {"EMISSION": page_emission, "PROPERTIES": page_properties}),
             "pt_kill": ([("KILL", "Kill")], {"KILL": _with_scope(page_kill)}),
             "pt_spin": ([("SPIN", "Spin")], {"SPIN": _with_scope(page_spin)}),
             "pt_collide": ([("COLLIDE", "Collide")], {"COLLIDE": _with_scope(page_collide)}),
             "pt_group": ([("GROUP", "Group"), ("RENDER", "Render")], {"GROUP": page_group, "RENDER": page_render}),
             "pt_gravity": _force(page_gravity), "pt_wind": _force(page_wind), "pt_turbulence": _force(page_turbulence),
             "pt_rotation": _force(page_rotation), "pt_attractor": _force(page_attractor),
             "pt_fieldforce": _force(page_fieldforce), "pt_friction": _force(page_friction),
             "pt_colormapper": ([("MAPPER", "Mapper")], {"MAPPER": _with_scope(page_colormapper)}),
             "pt_datamapper": ([("MAPPER", "Mapper")], {"MAPPER": _with_scope(page_datamapper)})}
    from . import bars
    if "particles" in bars.GROUPS:
        bars.GROUPS["particles"][:] = []
    for k in ORDER:
        tabs, pg = pages[k]
        kinds.add(k, LABELS[k], ICONS[k], create=(lambda k: lambda context: create(context, k))(k), tabs=tabs, pages=pg,
                  titles={t: LABELS[k] if i == 0 else n for i, (t, n) in enumerate(tabs)}, describe=TIPS[k])
        kinds.menu_item("Simulate", LABELS[k], k)
        kinds.create_button("particles", LABELS[k], k)
    if _on_update not in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.append(_on_update)
    if _push_bodies not in bpy.app.handlers.frame_change_pre:
        bpy.app.handlers.frame_change_pre.append(_push_bodies)
    if _handle is None:
        _handle = bpy.types.SpaceView3D.draw_handler_add(_draw, (), "WINDOW", "POST_VIEW")
    from . import handles
    handles.outlines(outlines)


def unregister():
    global _handle
    if _on_update in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_update)
    if _push_bodies in bpy.app.handlers.frame_change_pre:
        bpy.app.handlers.frame_change_pre.remove(_push_bodies)
    if _handle is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_handle, "WINDOW")
        _handle = None
    from . import handles
    if outlines in handles.OUTLINES:
        handles.OUTLINES.remove(outlines)
    for n in PROPS:
        if hasattr(bpy.types.Object, n):
            delattr(bpy.types.Object, n)
    for c in reversed(classes):
        if getattr(c, "is_registered", False):
            bpy.utils.unregister_class(c)
