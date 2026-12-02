# SPDX-License-Identifier: GPL-3.0-or-later
"""One Render Queue job, run by a Blender of its own in the background (render_queue.py starts it):

    Blender -b --factory-startup <scene.blend> --python render_queue_job.py -- <job.json>

A separate Blender per job keeps Blenda's window free while the queue renders, and a render made in Blenda can run at
the same time. Blenda's own scene settings (named render settings, their frame range; variations) are read by
registering just those modules here, so the job renders what Render Settings shows.

job.json: {"mode": "probe" | "render", "file", "status", "camera", "rset", "variation", "output", "multipass", "log",
"resume", "stop_missing", "engine"}. engine: a renderer that replaces the scene's own ("" keeps it). probe writes the scene's cameras, render settings, variations, output path, frames and
missing textures to "status". render writes its progress to "status" after every frame and its log to "log"; with
resume on, frames already on disk are kept, so a stopped animation of single images goes on where it stopped (a movie
file starts again from its first frame)."""
import importlib
import json
import os
import platform
import sys
import time
import traceback

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
JOB = json.load(open(sys.argv[sys.argv.index("--") + 1]))
_log = []
_status = {"state": "loading", "pid": os.getpid()}
_mods = {}


def status(**kw):
    _status.update(kw)
    tmp = JOB["status"] + ".tmp"
    with open(tmp, "w") as f:
        json.dump(_status, f)
    os.replace(tmp, JOB["status"])


def log(section, text):
    """Each line keeps its section (System, Render, Scene) so the Log tab can filter them."""
    line = f"{time.strftime('%I:%M:%S %p')}  {text}"
    _log.append([section, line])
    status(log=_log[-400:])
    if JOB.get("log"):
        try:
            os.makedirs(os.path.dirname(JOB["log"]) or ".", exist_ok=True)
            with open(JOB["log"], "a") as f:
                f.write(f"[{section}] {line}\n")
        except OSError:
            pass


def blenda(name):
    """One of Blenda's modules, registered so the scene's own Blenda settings can be read; None if it is missing."""
    if name in _mods:
        return _mods[name]
    mod = None
    try:
        if os.path.dirname(HERE) not in sys.path:
            sys.path.insert(0, os.path.dirname(HERE))
        mod = importlib.import_module(f"{os.path.basename(HERE)}.{name}")
        mod.register()
    except Exception as ex:                      # an older Blenda without it, or it cannot run here: go on without
        print("Blenda 4D render queue:", name, "not available:", ex)
        mod = None
    _mods[name] = mod
    return mod


def cameras(scene):
    return [o for o in scene.objects if o.type == "CAMERA"]


def editor_camera(scene):
    """A scene without a camera renders what its largest saved 3D view showed, as Blenda's "Perspective" view."""
    best = None
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type == "VIEW_3D" and (best is None or area.width * area.height > best[0]):
                best = (area.width * area.height, area.spaces.active)
    if best is None:
        return None
    sp = best[1]
    r3d = sp.region_3d
    cam = bpy.data.cameras.new("Perspective")
    ob = bpy.data.objects.new("Perspective", cam)
    scene.collection.objects.link(ob)
    ob.matrix_world = r3d.view_matrix.inverted()
    cam.lens, cam.clip_start, cam.clip_end = sp.lens, sp.clip_start, sp.clip_end
    if r3d.view_perspective == "ORTHO":
        cam.type, cam.ortho_scale = "ORTHO", r3d.view_distance * 2
    return ob


def missing_textures():
    out = []
    for im in bpy.data.images:
        if im.source in ("FILE", "SEQUENCE", "MOVIE") and not im.packed_file and im.filepath:
            p = bpy.path.abspath(im.filepath)
            if not os.path.exists(p):
                out.append(os.path.basename(p))
    return sorted(set(out))


def render_sets(scene):
    rs = blenda("render_settings")
    if rs is None:
        return None, ["Scene"], 0
    rs.ensure(scene)
    return rs, [r.name for r in rs.sets(scene)], scene.b4d_rs_loaded


def variation_list(scene):
    var = blenda("variations")
    if var is None or not hasattr(scene, "b4d_variations"):
        return None, [], 0
    items = [(v.uid, v.name) for v in var.items(scene)]
    act = var.active(scene)
    return var, items, act.uid if act is not None else 0


def frames(scene, rs):
    if rs is None:
        return list(range(scene.frame_current, scene.frame_current + 1))
    first, last, step = rs.frame_span(scene)
    return list(range(first, last + 1, max(1, step)))


def movie(scene):
    fmt = scene.render.image_settings
    return getattr(fmt, "media_type", "") == "VIDEO" or fmt.file_format in ("FFMPEG", "AVI_JPEG", "AVI_RAW")


def scene_output(scene, rs):
    """Where the scene itself saves, or "" when its render setting does not save."""
    if rs is not None and not scene.b4d_render.save:
        return ""
    return bpy.path.abspath(scene.render.filepath)


def save_multipass(scene, f):
    """Every pass of the frame in one multilayer EXR at the job's Multi-Pass path."""
    base = JOB.get("multipass")
    im = bpy.data.images.get("Render Result")
    if not base or im is None:
        return None
    path = bpy.path.abspath(base) + f"{f:04d}.exr"
    fmt = scene.render.image_settings
    keep = (getattr(fmt, "media_type", None), fmt.file_format)
    try:
        if keep[0] is not None:
            fmt.media_type = "MULTI_LAYER_IMAGE"
        else:
            fmt.file_format = "OPEN_EXR_MULTILAYER"
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        im.save_render(path, scene=scene)
    finally:
        if keep[0] is not None:
            fmt.media_type = keep[0]
        fmt.file_format = keep[1]
    return path


def probe():
    scene = bpy.context.scene
    rs, names, active = render_sets(scene)
    var, variations, var_active = variation_list(scene)
    outputs, engines = [], []                   # each render setting keeps its own save path and renderer
    if rs is not None:
        for i in range(len(names)):
            rs.load(scene, i)
            outputs.append(scene_output(scene, rs))
            engines.append(scene.render.engine)
        rs.load(scene, active)
    found = dict(cameras=[o.name for o in cameras(scene)], rset_outputs=outputs, rset_engines=engines,
                 camera_default=scene.camera.name if scene.camera is not None else "",
                 rsets=names, rset_default=active, variations=variations, variation_default=var_active,
                 output=scene_output(scene, rs), frames=frames(scene, rs), movie=movie(scene),
                 textures=missing_textures(), resolution=[scene.render.resolution_x, scene.render.resolution_y],
                 engine=scene.render.engine)
    # each variation can bring its own camera and render setting (and with it the frames and save path): read them all
    by_variation = {}
    for uid, _name in (variations if var is not None else []):
        try:
            var.activate(scene, uid)
        except Exception as ex:                  # a variation that cannot be shown keeps the scene's own values
            log("Scene", f"Variation {_name} could not be read: {ex}")
            continue
        by_variation[str(uid)] = dict(camera_default=scene.camera.name if scene.camera is not None else "",
                                      rset_default=scene.b4d_rs_loaded if rs is not None else 0,
                                      output=scene_output(scene, rs), frames=frames(scene, rs))
    status(state="probed", by_variation=by_variation, **found)


def render():
    t0 = time.time()
    log("System", f"Blenda 4D render queue on Blender {bpy.app.version_string}, "
                  f"{platform.system()} {platform.release()}, {platform.machine()}")
    log("System", f"{os.cpu_count()} threads, Python {platform.python_version()}")
    scene = bpy.context.scene
    var, variations, _v = variation_list(scene)
    uid = JOB.get("variation", -1)
    if var is not None and uid is not None and uid >= 0 and any(u == uid for u, _n in variations):
        var.activate(scene, uid)                  # a variation can bring its own camera and render setting
    rs, names, active = render_sets(scene)
    index = JOB.get("rset", -1)
    if rs is not None and index is not None and 0 <= index < len(names) and index != scene.b4d_rs_loaded:
        rs.load(scene, index)
    index = scene.b4d_rs_loaded if rs is not None else 0
    cam = JOB.get("camera") or ""
    if cam == "Perspective":
        scene.camera = editor_camera(scene)
    elif cam and cam in scene.objects:
        scene.camera = scene.objects[cam]
    if scene.camera is None:
        scene.camera = editor_camera(scene)
    if scene.camera is None:
        log("Scene", "No camera and no saved view to render from")
        status(state="error", message="No camera in the scene")
        return
    if JOB.get("engine") and scene.render.engine != JOB["engine"]:
        try:                                     # the queue's Renderer choice wins over the scene's own
            scene.render.engine = JOB["engine"]
        except TypeError:
            log("Render", f"Renderer {JOB['engine']} is not available in this Blender")
            status(state="error", message=f"{JOB['engine']} is not available in this Blender")
            return
    if JOB.get("output"):
        scene.render.filepath = JOB["output"]
    elif not scene_output(scene, rs) or not scene.render.filepath:
        stem = os.path.splitext(os.path.basename(JOB["file"]))[0]
        scene.render.filepath = os.path.join(os.path.dirname(JOB["file"]), stem + "_")
    scene.render.use_file_extension = True
    out = bpy.path.abspath(scene.render.filepath)
    todo = frames(scene, rs)
    if rs is not None and not scene.b4d_render.use_scene_fps:
        scene.render.fps, scene.render.fps_base = scene.b4d_render.fps, 1.0
    gone = missing_textures()
    log("Scene", f"File {JOB['file']}")
    vname = next((n for u, n in variations if u == getattr(scene, "b4d_var_active", -1)), "")
    log("Scene", f"Render setting {names[index] if index < len(names) else ''}, camera {scene.camera.name}"
                 f"{', variation ' + vname if vname else ''}, {scene.render.engine}")
    log("Scene", f"{scene.render.resolution_x} x {scene.render.resolution_y}, frames {todo[0]} to {todo[-1]} ({len(todo)})")
    for name in gone:
        log("Scene", f"Missing texture {name}")
    if gone and JOB.get("stop_missing"):
        status(state="error", message="Missing textures", textures=gone)
        return
    status(state="rendering", total=len(todo), done=0, started=t0, textures=gone, camera=scene.camera.name, output=out)
    if rs is not None:
        rs.prime_simulations(scene, todo[-1])
    if movie(scene):
        scene.frame_start, scene.frame_end = min(todo), max(todo)
        log("Render", "Movie file: rendering the whole range")

        def wrote(sc, *_a):
            status(done=sc.frame_current - todo[0] + 1, frame=sc.frame_current)
        bpy.app.handlers.render_write.append(wrote)
        bpy.ops.render.render(animation=True)
        status(state="finished", done=len(todo), last=scene.render.frame_path(frame=todo[0]), seconds=time.time() - t0)
        log("Render", f"Finished in {time.time() - t0:.1f} s")
        return
    done = 0
    for f in todo:
        path = scene.render.frame_path(frame=f)
        if JOB.get("resume") and os.path.exists(path):
            done += 1
            log("Render", f"Frame {f} already on disk, kept")
            status(done=done, last=path, frame=f)
            continue
        t = time.time()
        scene.frame_set(f)
        bpy.ops.render.render()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        bpy.data.images["Render Result"].save_render(path, scene=scene)   # keeps the frame number in the name
        mp = save_multipass(scene, f)
        if mp:
            log("Render", f"Multi-pass image -> {os.path.basename(mp)}")
        done += 1
        log("Render", f"Frame {f} in {time.time() - t:.1f} s -> {os.path.basename(path)}")
        status(done=done, last=path, frame=f, frame_seconds=time.time() - t)
    status(state="finished", seconds=time.time() - t0)
    log("Render", f"Finished {done} frame(s) in {time.time() - t0:.1f} s")


try:
    probe() if JOB["mode"] == "probe" else render()
except Exception as ex:
    log("Render", "Error: " + str(ex))
    status(state="error", message=str(ex), trace=traceback.format_exc())
