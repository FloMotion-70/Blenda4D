# SPDX-License-Identifier: GPL-3.0-or-later
"""Render Queue: saved scenes rendered one after the other, in the background, while Blenda stays free.

A floating window (Render > Render Queue...), built from Blender's own menus, buttons, labels and fields:
  - the menu bar (File, Jobs, Show/Filter) and, at its right, a button that shows the job list only;
  - the toolbar: Open, Add Current Scene | Start, Stop | Remove, Remove All, Edit Scene | Render Viewer, Show Image;
  - the job list: Pos., Render (on or off; a finished job switches off), File, Status (a mark and a word: Done,
    In progress, Failed, Stopped, Waiting), Variation, Camera, Render Setting, Renderer, Message (a progress bar with
    the frame while the job renders);
  - the Basic and Log tabs: the selected job's last frame, its details, progress and times, the Variation, Render
    Setting and Camera it renders with, and where it saves; or its log.

Each job renders the scene as saved, in a Blender of its own started in the background (render_queue_job.py), so the
window, the viewport and a render in the Render Viewer keep working. One job runs at a time, top to bottom. The list is
kept on disk (B4D_RQ_DIR, or Blenda's folder beside Blender's preferences) and comes back after a restart; a job that
was rendering when Blenda closed comes back as Stopped, and Start goes on with the frames still missing."""
import atexit
import json
import os
import platform
import signal
import subprocess
import sys
import time

import bpy

from . import roles

ROLE = "RENDER_QUEUE"
FLAGS = ("show_properties_render", "show_properties_world")
RUNNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "render_queue_job.py")
POLL = 0.5

STATUS = {"queue": "Waiting", "progress": "In progress", "finished": "Done", "stopped": "Stopped", "error": "Failed"}
# (title, share of the list's width)
COLUMNS = (("Pos.", 0.05), ("Render", 0.06), ("File", 0.16), ("Status", 0.13), ("Variation", 0.10),
           ("Camera", 0.11), ("Render Setting", 0.12), ("Renderer", 0.09), ("Message", 0.18))
PREFS_DEFAULT = {"engine": "", "stop_missing": False, "check_textures": True, "save_log": True,
                 "log_system": True, "log_render": True, "log_scene": True}
FINDER = {"Darwin": "Finder", "Windows": "Explorer"}.get(platform.system(), "File Browser")
DOT = {"finished": "STRIP_COLOR_04", "error": "STRIP_COLOR_01", "progress": "STRIP_COLOR_02", "warn": "STRIP_COLOR_01",
       "none": "STRIP_COLOR_09"}


def folder():
    return os.environ.get("B4D_RQ_DIR") or bpy.utils.user_resource("CONFIG", path=os.path.join("blenda4d", "render_queue"), create=True)


def list_path():
    return os.path.join(folder(), "jobs.json")


class State:
    def __init__(self):
        self.jobs, self.selected, self.active, self.anchor = [], set(), None, None
        self.running, self.proc, self.current = False, None, None
        self.probes = {}                         # job id -> Popen of its probe
        self.list_file = None                    # jobs.json path from the last save, used when quitting
        self.prefs = dict(PREFS_DEFAULT)
        self.next_id = 1
        self.compact = False
        self.loaded = False


S = State()
_keymaps = []
_previews = [None]
reveal_hook = [None]          # tests put a function here so nothing opens in the Finder


# --- the list on disk ---------------------------------------------------------------------------------------------
def _new_job(path):
    job = {"id": S.next_id, "file": path, "enabled": True, "status": "queue", "camera": "", "rset": -1,
           "variation": -1, "output": "", "multipass": "", "log": "", "auto_rename": True,
           "message": "Reading the scene...", "added": time.strftime("%A, %B %-d, %Y, %-I:%M:%S %p"),
           "cameras": [], "camera_default": "", "rsets": [], "rset_default": 0, "variations": [],
           "variation_default": 0, "out_scene": "", "frames": [], "movie": False, "textures": [], "done": 0,
           "total": 0, "engine": "", "engine_set": "", "rset_outputs": [], "rset_engines": [], "by_variation": {}, "started": 0.0, "seconds": 0.0, "last": "", "last_frame": None, "log_lines": [], "probed": False}
    S.next_id += 1
    return job


def sync_rows():
    """The File cells are toggles of WindowManager.b4d_rq.rows (one per job, in list order): a toggle acts as soon as
    it is pressed, so a press on a job can start dragging it."""
    wm = bpy.context.window_manager
    props = getattr(wm, "b4d_rq", None) if wm else None
    if props is None:
        return
    rows = props.rows
    if [r.jid for r in rows] == [j["id"] for j in S.jobs]:
        return
    rows.clear()
    for j in S.jobs:
        rows.add().jid = j["id"]


def save():
    try:
        sync_rows()
    except (AttributeError, RuntimeError):     # while Blender is drawing, or closing: the next change syncs
        pass
    os.makedirs(folder(), exist_ok=True)
    S.list_file = list_path()                   # remembered for quitting, when Blender can no longer be asked
    _write(S.list_file)


def _write(path):
    """Write the job list. Pure Python: it also runs while Blender quits, after its data is freed."""
    keep = [{k: v for k, v in j.items() if k != "log_lines"} for j in S.jobs]
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"jobs": keep, "prefs": S.prefs, "next_id": S.next_id, "compact": S.compact}, f)
    os.replace(tmp, path)


def load():
    S.loaded = True
    data = _read(list_path())
    if not data:
        return
    S.prefs.update(data.get("prefs", {}))
    S.next_id = data.get("next_id", 1)
    S.compact = data.get("compact", False)
    S.jobs = data.get("jobs", [])
    keep = S.next_id
    fresh = _new_job("")
    S.next_id = keep
    for j in S.jobs:
        for k, v in fresh.items():
            j.setdefault(k, v)
        if j["status"] == "progress":                    # Blenda closed while it rendered
            j["status"], j["message"] = "stopped", "Stopped when Blenda closed"
        if not j["probed"]:                              # closed before the scene was read: read it again
            S.probes[j["id"]] = _launch(j, "probe")
        got = _read(_status_path(j))
        if got:
            j["log_lines"] = got.get("log", [])
    if S.jobs:
        S.active = S.jobs[0]["id"]
        S.selected = {S.active}
    if S.probes:
        _ensure_timer()


def job(jid):
    return next((j for j in S.jobs if j["id"] == jid), None)


def active():
    return job(S.active)


def selected_jobs():
    return [j for j in S.jobs if j["id"] in S.selected]


def _status_path(j, kind="render"):
    return os.path.join(folder(), f"job_{j['id']}_{kind}.json")


def _read(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# --- what a job writes ----------------------------------------------------------------------------------------------
def default_log(j):
    return os.path.splitext(j["file"])[0] + "_render_log.txt"


def default_output(j):
    return os.path.join(os.path.dirname(j["file"]), os.path.splitext(os.path.basename(j["file"]))[0] + "_")


def rset_index(j):
    i = j["rset"] if 0 <= j["rset"] < len(j["rsets"]) else j["rset_default"]
    return i if 0 <= i < max(1, len(j["rsets"])) else 0


def scene_output(j):
    """Where the job's scene saves with the render setting the job uses ("" when that setting does not save)."""
    outs = j.get("rset_outputs") or []
    return outs[rset_index(j)] if rset_index(j) < len(outs) else j["out_scene"]


def scene_engine(j):
    engines = j.get("rset_engines") or []
    return engines[rset_index(j)] if rset_index(j) < len(engines) else j.get("engine", "")


def output_of(j):
    return j["output"] or scene_output(j) or default_output(j)


def effective_outputs():
    """Auto Rename: a job that saves where a job above it already saves gets its place in the list added to the name."""
    seen, out = set(), {}
    for pos, j in enumerate(S.jobs, 1):
        path = output_of(j)
        if j["auto_rename"] and path in seen:
            path = f"{path.rstrip('_')}_{pos}_"
        seen.add(path)
        out[j["id"]] = path
    return out


def camera_label(j):
    cam = j["camera"] or j["camera_default"] or ("Perspective" if j["probed"] else "")
    return cam + (" (Default)" if not j["camera"] and cam else "")


def rset_label(j):
    if not j["rsets"]:
        return ""
    i = j["rset"] if 0 <= j["rset"] < len(j["rsets"]) else j["rset_default"]
    i = i if 0 <= i < len(j["rsets"]) else 0
    return j["rsets"][i] + (" (Default)" if i == j["rset_default"] else "")


def variation_label(j):
    if not j["variations"]:
        return "Default" if j["probed"] else ""
    uid = j["variation"] if j["variation"] >= 0 else j["variation_default"]
    name = next((n for u, n in j["variations"] if u == uid), j["variations"][0][1])
    return name + (" (Default)" if j["variation"] < 0 else "")


RESULT = {"finished": "done__queue", "progress": "rendering__queue", "error": "failed__queue"}   # tools/tint_icons.py


def dot(j):
    """The Status column's mark: green check done, yellow dot in progress, red dot failed, grey dot waiting or stopped.
    Returns (icon_value, icon): the coloured icon when it is installed, else Blender's strip colour."""
    from . import icons
    p = icons._load().get(RESULT.get(j["status"], "waiting__queue"))
    if p is not None:
        return p.icon_id, "NONE"
    return 0, DOT.get(j["status"], DOT["none"])


def clock(seconds):
    seconds = int(seconds or 0)
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"


# --- background Blenders ----------------------------------------------------------------------------------------------
def _launch(j, mode, resume=False):
    os.makedirs(folder(), exist_ok=True)
    status = _status_path(j, mode)
    if os.path.exists(status):
        os.remove(status)
    spec = {"mode": mode, "file": j["file"], "status": status}
    if mode == "render":
        out = effective_outputs().get(j["id"], "")
        spec.update(camera=j["camera"], rset=j["rset"], variation=j["variation"],
                    output=out if (j["output"] or out != scene_output(j)) else "", multipass=j["multipass"],
                    resume=resume, stop_missing=S.prefs["stop_missing"], engine=engine_override(j),
                    log=(j["log"] or default_log(j)) if S.prefs["save_log"] else "")
    path = os.path.join(folder(), f"job_{j['id']}_{mode}_spec.json")
    with open(path, "w") as f:
        json.dump(spec, f)
    kw = {"start_new_session": True} if os.name != "nt" else {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    return subprocess.Popen([bpy.app.binary_path, "-b", "--factory-startup", j["file"], "--python", RUNNER, "--", path],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)


def add(path, variation=-1):
    """A saved scene into the list; its cameras, render settings and variations are read in the background."""
    path = bpy.path.abspath(path)
    if not os.path.isfile(path):
        return None
    j = _new_job(path)
    j["variation"] = variation
    S.jobs.append(j)
    S.selected, S.active, S.anchor = {j["id"]}, j["id"], j["id"]
    S.probes[j["id"]] = _launch(j, "probe")
    save()
    _ensure_timer()
    redraw()
    return j


def _apply_probe(j, data):
    j["probed"] = True
    if data is None or data.get("state") == "error":
        j["status"], j["message"] = "error", (data or {}).get("message", "The scene could not be read")
        return
    for k in ("cameras", "camera_default", "rsets", "rset_default", "variations", "variation_default", "frames", "movie",
              "engine", "rset_outputs", "rset_engines"):
        j[k] = data.get(k, j[k])
    j["out_scene"] = data.get("output", "")
    j["by_variation"] = data.get("by_variation", {})
    follow_variation(j)
    j["textures"] = data.get("textures", []) if S.prefs["check_textures"] else []
    j["total"] = len(j["frames"])
    if j["status"] == "queue":
        j["message"] = ("Missing textures: " + ", ".join(j["textures"][:3])) if j["textures"] else \
            ("" if j["output"] or j["out_scene"] else "No save path: images go beside the scene")


def follow_variation(j):
    """The job shows the camera, render setting, frames and save path its variation brings (as its defaults)."""
    uid = j["variation"] if j["variation"] >= 0 else j["variation_default"]
    found = (j.get("by_variation") or {}).get(str(uid))
    if not found:
        return
    j["camera_default"], j["rset_default"] = found["camera_default"], found["rset_default"]
    j["out_scene"], j["frames"] = found["output"], found["frames"]
    if j["status"] in ("queue", "stopped"):
        j["total"] = len(j["frames"])


def can_start():
    return not S.running and any(j["enabled"] and j["status"] in ("queue", "stopped") for j in S.jobs)


def start():
    if S.running:
        return
    S.running = True
    _next()
    redraw()


def _next():
    if S.proc is not None:
        return
    for j in S.jobs:
        if j["enabled"] and j["probed"] and j["status"] in ("queue", "stopped"):
            resume = j["status"] == "stopped"
            if not resume:
                j["log_lines"], j["done"], j["last"], j["last_frame"] = [], 0, "", None
            S.proc, S.current = _launch(j, "render", resume), j["id"]
            j["status"], j["message"], j["started"] = "progress", "Rendering", time.time()
            save()
            _ensure_timer()
            return
    if not any(j["enabled"] and not j["probed"] for j in S.jobs):
        S.running = False                            # nothing left (a job still being read starts when it is read)
    save()


def _kill(proc):
    try:
        if os.name == "nt":
            proc.terminate()
        else:
            os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        try:
            proc.terminate()
        except OSError:
            pass


def stop(message="Stopped"):
    S.running = False
    if S.proc is not None:
        _kill(S.proc)
        j = job(S.current)
        if j:
            j["status"] = "stopped"
            j["message"] = message + ("" if j["movie"] else ": Start goes on with the frames still missing")
        S.proc, S.current = None, None
    save()
    redraw()


def _poll():
    changed = False
    for jid, proc in list(S.probes.items()):
        if proc.poll() is not None:
            j = job(jid)
            if j:
                _apply_probe(j, _read(_status_path(j, "probe")))
                save()
            del S.probes[jid]
            changed = True
            if S.running and S.proc is None:
                _next()
    if S.proc is not None:
        j = job(S.current)
        data = _read(_status_path(j, "render")) if j else None
        if j and data:
            j["log_lines"] = data.get("log", j["log_lines"])
            j["done"], j["total"] = data.get("done", j["done"]), data.get("total", j["total"]) or j["total"]
            j["last"] = data.get("last", j["last"])
            j["last_frame"] = data.get("frame", j["last_frame"])
            j["seconds"] = time.time() - j["started"]
            if data.get("textures"):
                j["textures"] = data["textures"]
            changed = True
        if S.proc.poll() is not None:
            if j:
                if (data or {}).get("state") == "finished":
                    j["status"], j["message"] = "finished", ""      # Status says Done; Message shows the file
                    j["enabled"] = False             # done: its Render box goes off, so the next run skips it
                else:
                    j["status"] = "error"
                    j["message"] = (data or {}).get("message") or "The render stopped with an error"
            S.proc, S.current = None, None
            save()
            if S.running:
                _next()
            changed = True
    if changed:
        redraw()
    return POLL if (S.probes or S.proc is not None or S.running) else None


def _ensure_timer():
    if not bpy.app.timers.is_registered(_poll):
        bpy.app.timers.register(_poll, first_interval=0.2, persistent=True)


def _at_exit():
    """Blender is quitting: no job keeps rendering with nobody watching it."""
    for proc in list(S.probes.values()) + ([S.proc] if S.proc is not None else []):
        _kill(proc)
    if S.proc is not None:
        j = job(S.current)
        if j:
            j["status"], j["message"] = "stopped", "Stopped when Blenda closed"
        # Never save() here: it reads Blender's windows, which are already freed, and Blender crashed on quit.
        if S.list_file:
            try:
                _write(S.list_file)
            except OSError:
                pass


# --- commands ---------------------------------------------------------------------------------------------------------
def reveal(path):
    if not path:
        return
    if reveal_hook[0] is not None:
        return reveal_hook[0](path)
    target = path if os.path.exists(path) else os.path.dirname(path)
    if not target or not os.path.exists(target):
        return
    system = platform.system()
    if system == "Darwin":
        subprocess.Popen(["open", "-R", target] if os.path.isfile(target) else ["open", target])
    elif system == "Windows":
        subprocess.Popen(["explorer", "/select,", target] if os.path.isfile(target) else ["explorer", target])
    else:
        subprocess.Popen(["xdg-open", target if os.path.isdir(target) else os.path.dirname(target)])


def first_image(j):
    if j["last"] and os.path.exists(j["last"]):
        return j["last"]
    base = effective_outputs().get(j["id"]) or ""
    where = os.path.dirname(base)
    if os.path.isdir(where):
        stem = os.path.basename(base)
        hits = sorted(f for f in os.listdir(where) if f.startswith(stem) and not f.endswith(".txt"))
        if hits:
            return os.path.join(where, hits[0])
    return ""


def enabled_cmd(cmd):
    sel, j = selected_jobs(), active()
    return {"start": can_start(), "stop": S.running or S.proc is not None, "delete": bool(sel),
            "delete_all": bool(S.jobs), "edit": bool(sel), "up": bool(sel), "down": bool(sel),
            "revert": bool(sel), "open_viewer": bool(j and first_image(j)), "show_image": bool(j and first_image(j)),
            "show_scene": bool(j), "show_multipass": bool(j and j["multipass"]),
            "open_log": bool(j and os.path.exists(j["log"] or default_log(j)))}.get(cmd, True)


def move(step):
    """Move the selected jobs up (-1) or down (+1); the job that is rendering stays where it is."""
    ids = [j["id"] for j in S.jobs]
    order = sorted((i for i, jid in enumerate(ids) if jid in S.selected), reverse=step > 0)
    for i in order:
        k = i + step
        if 0 <= k < len(S.jobs) and S.jobs[k]["id"] not in S.selected:
            S.jobs[i], S.jobs[k] = S.jobs[k], S.jobs[i]
    save()


def run(cmd, context=None):
    j = active()
    if cmd == "compact":
        S.compact = not S.compact
        save()
    elif cmd == "start":
        start()
    elif cmd == "stop":
        stop()
    elif cmd in ("delete", "delete_all"):
        gone = {o["id"] for o in (S.jobs if cmd == "delete_all" else selected_jobs())}
        if S.current in gone:
            stop()
        for jid in gone:
            proc = S.probes.pop(jid, None)
            if proc is not None:
                _kill(proc)
        S.jobs = [o for o in S.jobs if o["id"] not in gone]
        S.active = S.jobs[0]["id"] if S.jobs else None
        S.selected = {S.active} if S.active else set()
        save()
    elif cmd in ("up", "down"):
        move(-1 if cmd == "up" else 1)
    elif cmd == "revert":
        for o in selected_jobs():
            o["camera"], o["rset"], o["variation"], o["output"], o["multipass"], o["log"] = "", -1, -1, "", "", ""
            o["engine_set"] = ""
            follow_variation(o)
        save()
    elif cmd == "open_viewer" and j:
        path = first_image(j)
        if path:
            from . import viewer
            viewer.add_file(path)
            viewer.open_docked(context or bpy.context)
    elif cmd == "show_scene" and j:
        reveal(j["file"])
    elif cmd == "show_image" and j:
        reveal(first_image(j) or effective_outputs().get(j["id"]))
    elif cmd == "show_multipass" and j and j["multipass"]:
        reveal(bpy.path.abspath(j["multipass"]))
    elif cmd == "open_log" and j:
        path = j["log"] or default_log(j)
        if os.path.exists(path):
            if reveal_hook[0] is not None:
                reveal_hook[0](path)
            else:
                bpy.ops.wm.path_open(filepath=path)
    elif cmd == "update_log":
        _poll()
    elif cmd in ("stop_missing", "check_textures", "log_system", "log_render", "log_scene", "save_log"):
        S.prefs[cmd] = not S.prefs[cmd]
        if cmd == "check_textures" and not S.prefs[cmd]:
            for o in S.jobs:
                o["textures"] = []
        save()
    redraw()


TIPS = {
    "start": "Render every ticked job, from the top of the list down, one at a time in the background",
    "stop": "Stop rendering. A job of single images goes on with its missing frames at the next Start",
    "delete": "Take the selected jobs out of the list (no file is deleted)",
    "delete_all": "Take every job out of the list (no file is deleted)",
    "edit": "Open the selected job's scene here; save it so the queue renders the change",
    "up": "Move the selected jobs one place up: the list renders from the top", "down": "Move the selected jobs one place down",
    "revert": "Give the selected jobs back the variation, render setting, camera, renderer and paths their scene has saved",
    "stop_missing": "A scene with missing textures fails at once, and the queue goes on with the next job",
    "check_textures": "Look for missing textures as a scene is added, and list them in its Message",
    "save_log": "Write each job's log to a text file as it renders (the Log path)",
    "open_viewer": "Show the selected job's images in the Render Viewer",
    "show_scene": f"Show the selected job's scene file in the {FINDER}",
    "show_image": f"Show the selected job's rendered images in the {FINDER}",
    "show_multipass": f"Show the selected job's multi-pass images in the {FINDER}",
    "open_log": "Open the selected job's log file", "update_log": "Read the newest lines of the log",
    "log_system": "Show the lines about the computer and Blender in the Log tab",
    "log_render": "Show the lines about each frame in the Log tab",
    "log_scene": "Show the lines about the scene (camera, size, textures) in the Log tab",
    "compact": "Show only the job list, or the job list with the selected job's details below",
}


class BLENDA4D_OT_rq_cmd(bpy.types.Operator):
    bl_idname = "blenda4d.rq_cmd"
    bl_label = "Render Queue"
    bl_options = {"INTERNAL"}
    cmd: bpy.props.StringProperty()

    @classmethod
    def description(cls, context, props):
        return TIPS.get(props.cmd, "")

    def execute(self, context):
        run(self.cmd, context)
        redraw()
        return {"FINISHED"}


class BLENDA4D_OT_rq_open(bpy.types.Operator):
    bl_idname = "blenda4d.rq_open"
    bl_label = "Open"
    bl_description = "Add saved scenes to the Render Queue"
    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    directory: bpy.props.StringProperty(subtype="DIR_PATH")
    files: bpy.props.CollectionProperty(type=bpy.types.OperatorFileListElement)
    filter_glob: bpy.props.StringProperty(default="*.blend", options={"HIDDEN"})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        names = [f.name for f in self.files if f.name] or [os.path.basename(self.filepath)]
        for name in names:
            add(os.path.join(self.directory or os.path.dirname(self.filepath), name))
        return {"FINISHED"}


class BLENDA4D_OT_rq_add_current(bpy.types.Operator):
    bl_idname = "blenda4d.rq_add_current"
    bl_label = "Add Current Scene"
    bl_description = "Add this scene, as it is saved, to the Render Queue"
    all_variations: bpy.props.BoolProperty(default=False, options={"SKIP_SAVE"})

    @classmethod
    def description(cls, context, props):
        if props.all_variations:
            return "Add this scene, as it is saved, to the Render Queue once for each of its variations"
        return cls.bl_description

    def execute(self, context):
        path = bpy.data.filepath
        if not path:
            self.report({"WARNING"}, "Save the scene first: the Render Queue renders saved scenes")
            return {"CANCELLED"}
        uids = [-1]
        if self.all_variations:
            items = getattr(context.scene, "b4d_variations", None)
            uids = [v.uid for v in items] if items is not None and len(items) else [-1]
        for uid in uids:
            j = add(path, uid)
            if j and bpy.data.is_dirty:
                j["message"] = "Unsaved changes are not rendered"
        if bpy.data.is_dirty:
            self.report({"INFO"}, "Added the saved scene: changes not saved yet are not in the queue")
        return {"FINISHED"}


def pick(jid, shift=False, toggle=False):
    """Select a job as a list does: a click selects it alone, Shift adds the jobs between it and the last one clicked,
    Ctrl or Cmd adds or removes it."""
    ids = [j["id"] for j in S.jobs]
    if jid not in ids:
        return False
    if shift and S.anchor in ids:
        a, b = sorted((ids.index(S.anchor), ids.index(jid)))
        S.selected = set(ids[a:b + 1])
    elif toggle:
        S.selected ^= {jid}
        S.anchor = jid
    else:
        S.selected, S.anchor = {jid}, jid
    S.active = jid if jid in S.selected else (next(iter(S.selected)) if S.selected else None)
    _thumb(active())
    redraw()
    return True


class BLENDA4D_OT_rq_pick(bpy.types.Operator):
    bl_idname = "blenda4d.rq_pick"
    bl_label = "Select Job"
    bl_description = "Select this job. Shift adds the jobs in between, Ctrl or Cmd adds or removes one"
    bl_options = {"INTERNAL"}
    jid: bpy.props.IntProperty()

    def invoke(self, context, event):
        return {"FINISHED"} if pick(self.jid, event.shift, event.ctrl or event.oskey) else {"CANCELLED"}

    def execute(self, context):
        S.selected, S.active, S.anchor = {self.jid}, self.jid, self.jid
        _thumb(active())
        redraw()
        return {"FINISHED"}


# --- drag to reorder ----------------------------------------------------------------------------------------------------
D = {}            # the drag under way: jid (pressed job), y (press, window pixels), mouse_y, dragging, only (select on release)
W = {"press": None, "window": 0}     # the watcher: the last press (x, y, shift, toggle, time) and its window
_drop_line = [None]    # the draw handler of the drop line


def _press_mods():
    p = W["press"]
    if p is None or time.time() - p[4] > 1.0:
        return False, False
    return p[2], p[3]


def row_pressed(jid):
    """A job's File cell was pressed: select it as a list does, and get ready to drag it (and the jobs selected with it)."""
    p = W["press"]
    if p is not None and D.get("press_t") == p[4]:
        return                                  # Blender's drag over toggles reached another row: the same press
    shift, toggle = _press_mods()
    if not shift and not toggle and jid in S.selected and len(S.selected) > 1:
        D.update(jid=jid, only=True)            # keep the selection to drag it; a plain click selects this one alone
    else:
        pick(jid, shift, toggle)
        D.update(jid=jid, only=False)
    D["y"] = p[1] if p is not None else None
    D["press_t"] = p[4] if p is not None else None
    D["dragging"] = False
    ensure_watcher()
    if p is not None:
        bpy.app.timers.register(_start_drag, first_interval=0.0)


def _finish_press():
    """The press is over. Its button may still report itself pressed (on the job now in its row): that is ignored."""
    t = D.get("press_t")
    D.clear()
    D["press_t"] = t


def _start_drag():
    """The drag follows the mouse ahead of Blender's own drag over toggles (which would switch the rows it crosses)."""
    win = window()
    area = next((a for a in win.screen.areas if roles.role(a) == ROLE), None) if win else None
    if area is None or D.get("jid") is None:
        return None
    try:
        with bpy.context.temp_override(window=win, area=area):
            bpy.ops.blenda4d.rq_drag("INVOKE_DEFAULT")
    except (RuntimeError, ReferenceError) as ex:
        print("Blenda 4D: render queue drag not started:", ex)
    return None


class BLENDA4D_OT_rq_drag(bpy.types.Operator):
    """Moves the pressed job (and the jobs selected with it) to where the mouse lets go; a line shows where."""
    bl_idname = "blenda4d.rq_drag"
    bl_label = "Move Jobs"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        D["drag_op"] = True
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        if D.get("jid") is None or (event.type == "LEFTMOUSE" and event.value == "PRESS"):
            return {"FINISHED", "PASS_THROUGH"}  # its press is over (a new press starts a new drag)
        if event.type in ("MOUSEMOVE", "INBETWEEN_MOUSEMOVE"):
            D["mouse_y"] = event.mouse_y
            if not D["dragging"] and not D.get("cancelled") and D.get("y") is not None and                     abs(event.mouse_y - D["y"]) > pitch() * 0.4:
                D["dragging"] = True
            if D["dragging"]:
                redraw()
            p = W["press"]
            if not D.get("above") and p is not None and                     abs(event.mouse_x - p[0]) + abs(event.mouse_y - p[1]) > _toggle_drag_threshold():
                # this move starts Blender's own drag over toggles, which would then take every event up to and
                # including the release; follow from above it instead, so the release reaches here first
                D["above"] = True
                bpy.app.timers.register(_start_drag, first_interval=0.0)
                return {"FINISHED", "PASS_THROUGH"}
            return {"PASS_THROUGH"}
        if event.type == "LEFTMOUSE" and event.value == "RELEASE":
            if D["dragging"]:
                D["mouse_y"] = event.mouse_y
                drop()
            elif D.get("only") and not D.get("cancelled"):
                pick(D["jid"])
            _finish_press()
            redraw()
            return {"FINISHED", "PASS_THROUGH"}    # Blender's own drag handling ends on the same release
        if event.type in ("ESC", "RIGHTMOUSE") and D["dragging"]:
            D["dragging"], D["cancelled"] = False, True
            redraw()
            return {"RUNNING_MODAL"}
        return {"PASS_THROUGH"}


def _toggle_drag_threshold():
    """How far the mouse moves, held on a toggle, before Blender's drag over toggles starts (as Blender measures it)."""
    prefs = bpy.context.preferences
    return min(prefs.inputs.drag_threshold_mouse * prefs.system.ui_scale, round(20 * prefs.system.ui_scale) / 2)


def pitch():
    """One job row's height in the queue's region, in pixels (Blender's widget unit, with the region's zoom)."""
    prefs = bpy.context.preferences.system
    unit = round(18 * prefs.ui_scale) + 2 * prefs.pixel_size
    w = window()
    region = next((r for a in w.screen.areas if roles.role(a) == ROLE for r in a.regions if r.type == "WINDOW"), None) if w else None
    if region is None:
        return unit
    v2d = region.view2d
    a, b = v2d.view_to_region(0, 0, clip=False)[1], v2d.view_to_region(0, 1000, clip=False)[1]
    return unit * abs(b - a) / 1000 if b != a else unit


def drop_slot():
    """Where the dragged jobs would land: 0 (above the first) to len(jobs) (below the last)."""
    ids = [j["id"] for j in S.jobs]
    if D.get("jid") not in ids or D.get("y") is None or D.get("mouse_y") is None:
        return None
    i = ids.index(D["jid"])
    d = (D["y"] - D["mouse_y"]) / pitch()     # rows travelled, down is positive
    h = i + round(d)
    slot = h if d - (h - i) < 0 else h + 1
    return max(0, min(len(ids), slot))


def drop():
    slot = drop_slot()
    if slot is None:
        return False
    if D["jid"] not in S.selected:
        S.selected = {D["jid"]}
    moving = [j for j in S.jobs if j["id"] in S.selected]
    rest = [j for j in S.jobs if j["id"] not in S.selected]
    at = sum(1 for j in S.jobs[:slot] if j["id"] not in S.selected)
    new = rest[:at] + moving + rest[at:]
    if [j["id"] for j in new] == [j["id"] for j in S.jobs]:
        return False
    S.jobs = new
    save()
    return True


def _draw_line():
    if not D.get("dragging"):
        return
    ctx = bpy.context
    if ctx.window is None or ctx.window.as_pointer() != W["window"] or roles.role(ctx.area) != ROLE:
        return
    slot = drop_slot()
    if slot is None:
        return
    ids = [j["id"] for j in S.jobs]
    i = ids.index(D["jid"])
    y = D["y"] - (slot - i) * pitch() + pitch() / 2 - ctx.region.y
    x0, x1 = 6, ctx.region.width - 20
    import gpu
    from gpu_extras.batch import batch_for_shader
    sh = gpu.shader.from_builtin("UNIFORM_COLOR")
    col = ctx.preferences.themes[0].user_interface.wcol_tool.inner_sel     # the blue of a pressed button
    gpu.state.line_width_set(2.0)
    batch = batch_for_shader(sh, "LINES", {"pos": [(x0, y), (x1, y)]})
    sh.uniform_float("color", (col[0], col[1], col[2], 1.0))
    sh.bind()
    batch.draw(sh)
    gpu.state.line_width_set(1.0)


class BLENDA4D_OT_rq_watch(bpy.types.Operator):
    """Notes each press in the Render Queue window, with its keys (Shift, Ctrl or Cmd), and passes every event on."""
    bl_idname = "blenda4d.rq_watch"
    bl_label = "Render Queue Mouse"
    bl_options = {"INTERNAL"}

    def invoke(self, context, event):
        W["window"] = context.window.as_pointer()
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        w = window()
        if w is None or w.as_pointer() != W["window"]:
            W["window"] = 0
            D.clear()
            return {"CANCELLED"}
        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            W["press"] = (event.mouse_x, event.mouse_y, event.shift, event.ctrl or event.oskey, time.time())
            D.clear()
        elif event.type == "LEFTMOUSE" and event.value == "RELEASE" and D.get("jid") is not None                 and not D.get("drag_op"):
            if D.get("only"):                   # a quick click inside a selection, let go before a drag began
                pick(D["jid"])
            _finish_press()
        return {"PASS_THROUGH"}


def ensure_watcher():
    """The watcher runs in the queue window (one at a time); started when the window opens or on the first press."""
    w = window()
    if w is None or W["window"] == w.as_pointer():
        return

    def start():
        win = window()
        if win is None or W["window"] == win.as_pointer():
            return None
        area = next((a for a in win.screen.areas if roles.role(a) == ROLE), None)
        if area is None:
            return None
        try:
            with bpy.context.temp_override(window=win, area=area):
                bpy.ops.blenda4d.rq_watch("INVOKE_DEFAULT")
        except (RuntimeError, ReferenceError) as ex:
            print("Blenda 4D: render queue mouse not followed:", ex)
        return None
    bpy.app.timers.register(start, first_interval=0.0)


def _row_get(self):
    return self.jid in S.selected


def _row_set(self, _value):
    row_pressed(self.jid)


class BLENDA4D_RQRow(bpy.types.PropertyGroup):
    jid: bpy.props.IntProperty()
    sel: bpy.props.BoolProperty(name="Select Job", get=_row_get, set=_row_set,
                                description="Select this job. Shift adds the jobs in between, Ctrl or Cmd adds or "
                                            "removes one. Drag it up or down to move it (with the jobs selected with it)")


RESULT_TIP = ("Status: green check, Done; yellow dot, In progress; red dot, Failed (the Message says why); grey dot, "
              "Waiting or Stopped")


class BLENDA4D_OT_rq_result(bpy.types.Operator):
    bl_idname = "blenda4d.rq_result"
    bl_label = "Result"
    bl_options = {"INTERNAL"}
    jid: bpy.props.IntProperty()

    @classmethod
    def description(cls, context, props):
        j = job(props.jid)
        if j is None:
            return RESULT_TIP
        now = {"finished": "Done: finished without errors", "progress": "In progress", "error": "Failed: " + j["message"],
               "stopped": "Stopped before it finished", "queue": "Not rendered yet"}.get(j["status"], "")
        if j["textures"] and j["status"] != "error":
            now += ". Missing textures: " + ", ".join(j["textures"][:5])
        return now + "\n" + RESULT_TIP

    def execute(self, context):
        if job(self.jid):                       # a click selects the job, as a click on its name does
            S.selected, S.active, S.anchor = {self.jid}, self.jid, self.jid
            redraw()
        return {"FINISHED"}


class BLENDA4D_OT_rq_enable(bpy.types.Operator):
    bl_idname = "blenda4d.rq_enable"
    bl_label = "Render"
    bl_description = "Render this job when the queue runs. Clicking a selected job's box switches all selected jobs"
    bl_options = {"INTERNAL"}
    jid: bpy.props.IntProperty()

    def execute(self, context):
        j = job(self.jid)
        if j is None:
            return {"CANCELLED"}
        on = not j["enabled"]
        for o in (selected_jobs() if self.jid in S.selected else [j]):
            o["enabled"] = on
            if on and o["status"] == "finished":     # ticked again after it finished: it renders again
                o["status"], o["message"], o["done"] = "queue", "", 0
        save()
        redraw()
        return {"FINISHED"}


class BLENDA4D_OT_rq_set(bpy.types.Operator):
    bl_idname = "blenda4d.rq_set"
    bl_label = "Set"
    bl_options = {"INTERNAL"}
    key: bpy.props.StringProperty()
    value: bpy.props.StringProperty()

    @classmethod
    def description(cls, context, props):
        return {"rset": "Render the selected jobs with this render setting",
                "camera": "Render the selected jobs through this camera",
                "variation": "Render the selected jobs as this variation",
                "engine_set": "Render the selected jobs with this renderer (Render Engine in Blender)"}.get(props.key, "")

    def execute(self, context):
        for j in selected_jobs():
            if self.key in ("rset", "variation"):
                j[self.key] = int(self.value)
                if self.key == "variation":
                    follow_variation(j)
            elif self.key in ("camera", "engine_set"):
                j[self.key] = self.value
        save()
        redraw()
        return {"FINISHED"}


class BLENDA4D_OT_rq_preset(bpy.types.Operator):
    bl_idname = "blenda4d.rq_preset"
    bl_label = "Render Queue Preset"
    bl_options = {"INTERNAL"}
    save: bpy.props.BoolProperty()
    filepath: bpy.props.StringProperty(subtype="FILE_PATH")
    filter_glob: bpy.props.StringProperty(default="*.json", options={"HIDDEN"})

    @classmethod
    def description(cls, context, props):
        return "Save the whole list to a file" if props.save else "Add the jobs saved in a list file"

    def invoke(self, context, event):
        self.filepath = os.path.join(folder(), "Render Queue List.json")
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        if self.save:
            keep = [{k: v for k, v in j.items() if k != "log_lines"} for j in S.jobs]
            with open(self.filepath, "w") as f:
                json.dump({"jobs": keep}, f, indent=1)
            return {"FINISHED"}
        data = _read(self.filepath)
        if not data:
            self.report({"WARNING"}, "Not a Render Queue list")
            return {"CANCELLED"}
        for old in data.get("jobs", []):
            j = add(old.get("file", ""), old.get("variation", -1))
            if j:
                for k in ("enabled", "camera", "rset", "engine_set", "output", "multipass", "log", "auto_rename"):
                    j[k] = old.get(k, j[k])
        save()
        return {"FINISHED"}


class BLENDA4D_OT_rq_edit(bpy.types.Operator):
    bl_idname = "blenda4d.rq_edit"
    bl_label = "Edit Scene"
    bl_description = TIPS["edit"]

    @classmethod
    def poll(cls, context):
        return active() is not None

    def execute(self, context):
        j = active()
        main = next((w for w in context.window_manager.windows if not w.screen.is_temporary), context.window)
        with context.temp_override(window=main):
            bpy.ops.wm.open_mainfile("INVOKE_DEFAULT", filepath=j["file"], display_file_selector=False)
        return {"FINISHED"}


class BLENDA4D_OT_rq_key(bpy.types.Operator):
    bl_idname = "blenda4d.rq_key"
    bl_label = "Render Queue Key"
    bl_options = {"INTERNAL"}
    what: bpy.props.StringProperty()

    @classmethod
    def poll(cls, context):
        return roles.role_of(context) == ROLE

    def execute(self, context):
        if self.what == "all":
            S.selected = {j["id"] for j in S.jobs}
        elif self.what in ("up", "down", "delete") and S.selected:
            run(self.what, context)
        redraw()
        return {"FINISHED"}


# --- menus --------------------------------------------------------------------------------------------------------------
MENUS = {
    "File": (("Open...", "open", "FILE_FOLDER"), ("Add Current Scene", "add_current", "ADD"),
             ("Add Current Scene with All Variations", "add_variations", "ADD"), None,
             ("Revert to Saved", "revert", "LOOP_BACK"), None,
             ("Load List...", "preset_load", "IMPORT"), ("Save List...", "preset_save", "EXPORT")),
    "Jobs": (("Start Rendering", "start", "PLAY"), ("Stop Rendering", "stop", "PAUSE"), None,
             ("Move Up", "up", "TRIA_UP"), ("Move Down", "down", "TRIA_DOWN"), None,
             ("Remove", "delete", "X"), ("Remove All", "delete_all", "TRASH"), None,
             ("Edit Scene", "edit", "FILE_BLEND"), None,
             ("Stop on Missing Textures", "stop_missing", "check"), ("Check Textures", "check_textures", "check"), None,
             ("Save Log Files", "save_log", "check")),
    "ShowFilter": (("Open in Render Viewer", "open_viewer", "IMAGE"), (f"Show in {FINDER}", "show_scene", "FILEBROWSER"),
                   (f"Show Image in {FINDER}", "show_image", "FILE_IMAGE"),
                   (f"Show Multi-Pass Image in {FINDER}", "show_multipass", "RENDERLAYERS"),
                   ("Open Log", "open_log", "TEXT"), None,
                   ("System", "log_system", "check"), ("Render", "log_render", "check"), ("Scene", "log_scene", "check")),
}


def menu_entries(layout, items):
    for item in items:
        if item is None:
            layout.separator()
            continue
        label, cmd, icon = item
        col = layout.column()
        if icon == "check":
            icon = "CHECKBOX_HLT" if S.prefs.get(cmd) else "CHECKBOX_DEHLT"
        col.enabled = enabled_cmd(cmd)
        if cmd == "open":
            col.operator(BLENDA4D_OT_rq_open.bl_idname, text=label, icon=icon)
        elif cmd in ("add_current", "add_variations"):
            col.operator(BLENDA4D_OT_rq_add_current.bl_idname, text=label, icon=icon).all_variations = cmd == "add_variations"
        elif cmd in ("preset_save", "preset_load"):
            col.operator(BLENDA4D_OT_rq_preset.bl_idname, text=label, icon=icon).save = cmd == "preset_save"
        elif cmd == "edit":
            col.operator(BLENDA4D_OT_rq_edit.bl_idname, text=label, icon=icon)
        elif coloured(cmd):
            col.operator(BLENDA4D_OT_rq_cmd.bl_idname, text=label, icon_value=coloured(cmd)).cmd = cmd
        else:
            col.operator(BLENDA4D_OT_rq_cmd.bl_idname, text=label, icon=icon).cmd = cmd


def _menu_class(key):
    def draw(self, context):
        menu_entries(self.layout, MENUS[key])
    return type(f"BLENDA4D_MT_rq_{key.lower()}", (bpy.types.Menu,),
                {"bl_idname": f"BLENDA4D_MT_rq_{key.lower()}", "bl_label": key, "draw": draw})


MENU_CLASSES = [_menu_class(k) for k in MENUS]


class BLENDA4D_MT_rq_rset(bpy.types.Menu):
    bl_idname = "BLENDA4D_MT_rq_rset"
    bl_label = "Render Setting"

    def draw(self, context):
        j = active()
        if j is None:
            return
        now = j["rset"] if 0 <= j["rset"] < len(j["rsets"]) else j["rset_default"]
        for i, name in enumerate(j["rsets"]):
            op = self.layout.operator(BLENDA4D_OT_rq_set.bl_idname, text=name + (" (Default)" if i == j["rset_default"] else ""),
                                      icon="CHECKMARK" if i == now else "BLANK1")
            op.key, op.value = "rset", str(i if i != j["rset_default"] else -1)


class BLENDA4D_MT_rq_camera(bpy.types.Menu):
    bl_idname = "BLENDA4D_MT_rq_camera"
    bl_label = "Camera"

    def draw(self, context):
        j = active()
        if j is None:
            return
        default = j["camera_default"] or "Perspective"
        now = j["camera"] or default
        others = sorted(c for c in j["cameras"] + ["Perspective"] if c != default)
        for name in [default] + others:                  # the scene's own camera first, then the others by name
            op = self.layout.operator(BLENDA4D_OT_rq_set.bl_idname, text=name + (" (Default)" if name == default else ""),
                                      icon="CHECKMARK" if name == now else "BLANK1")
            op.key, op.value = "camera", "" if name == default else name


class BLENDA4D_MT_rq_variation(bpy.types.Menu):
    bl_idname = "BLENDA4D_MT_rq_variation"
    bl_label = "Variation"

    def draw(self, context):
        j = active()
        if j is None:
            return
        if not j["variations"]:
            self.layout.label(text="This scene has no variations")
            return
        now = j["variation"] if j["variation"] >= 0 else j["variation_default"]
        for uid, name in j["variations"]:
            default = uid == j["variation_default"]
            op = self.layout.operator(BLENDA4D_OT_rq_set.bl_idname, text=name + (" (Default)" if default else ""),
                                      icon="CHECKMARK" if uid == now else "BLANK1")
            op.key, op.value = "variation", str(-1 if default else uid)


class BLENDA4D_MT_rq_engine(bpy.types.Menu):
    bl_idname = "BLENDA4D_MT_rq_engine"
    bl_label = "Renderer"

    def draw(self, context):
        j = active()
        if j is None:
            return
        queue = S.prefs.get("engine", "")
        first = ("Queue: " + ENGINE_NAMES.get(queue, queue)) if queue else \
            ("As Saved: " + ENGINE_NAMES.get(scene_engine(j), scene_engine(j)))
        op = self.layout.operator(BLENDA4D_OT_rq_set.bl_idname, text=first + " (Default)",
                                  icon="CHECKMARK" if not j["engine_set"] else "BLANK1")
        op.key, op.value = "engine_set", ""
        self.layout.separator()
        for k, name in engines():
            op = self.layout.operator(BLENDA4D_OT_rq_set.bl_idname, text=name,
                                      icon="CHECKMARK" if j["engine_set"] == k else "BLANK1")
            op.key, op.value = "engine_set", k


# --- the selected job's fields (Blender fields that read and write the job) -----------------------------------------------
def _path_get(key):
    def get(_self):
        j = active()
        if j is None:
            return ""
        if key == "output":
            return effective_outputs().get(j["id"], "")
        if key == "log":
            return j["log"] or default_log(j)
        return j[key]
    return get


def _path_set(key):
    def set_(_self, value):
        for j in selected_jobs():
            j[key] = bpy.path.abspath(value) if value else ""
        save()
        redraw()
    return set_


def _auto_get(_self):
    j = active()
    return bool(j and j["auto_rename"])


def _auto_set(_self, value):
    for j in selected_jobs():
        j["auto_rename"] = value
    save()


ENGINE_NAMES = {"BLENDER_EEVEE": "EEVEE", "BLENDER_EEVEE_NEXT": "EEVEE", "BLENDER_WORKBENCH": "Workbench",
                "CYCLES": "Cycles", "octane": "Octane"}
SAVED = "SAVED"
_engine_items = []
_engines = []


def find_engines():
    """The renderers this Blender has: its own and any an add-on brings (Octane only in a Blender that has it).
    Blender lists them only in the message it gives for a name it does not know. Not while drawing."""
    import re
    try:
        scene = bpy.context.scene or bpy.data.scenes[0]
        try:
            scene.render.engine = "?"
        except TypeError as ex:
            got = re.findall(r"'([^']+)'", str(ex).split(" in ", 1)[-1])
            if got:
                _engines[:] = got
    except (AttributeError, IndexError, RuntimeError):
        pass
    if not _engines:
        _engines[:] = [i.identifier for i in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]


def engines():
    if not _engines:
        find_engines()
    return [(k, ENGINE_NAMES.get(k, k.replace("_", " ").title())) for k in _engines]


def _engine_list(_self, _context):
    _engine_items[:] = [(SAVED, "As Saved", "Each job renders with the renderer its scene was saved with", 0)] + [
        (k, name, f"Every job renders with {name}, whatever its scene was saved with", i + 1)
        for i, (k, name) in enumerate(engines())]
    return _engine_items


def _engine_get(_self):
    want = S.prefs.get("engine", "") or SAVED
    return next((it[3] for it in _engine_items if it[0] == want), 0)


def _engine_set(_self, value):
    S.prefs["engine"] = next((it[0] for it in _engine_items if it[3] == value and it[0] != SAVED), "")
    save()
    redraw()


def engine_override(j):
    """The renderer that replaces the job's own: its own choice, else the queue's; "" keeps the scene's."""
    return j.get("engine_set", "") or S.prefs.get("engine", "")


def engine_label(j):
    """The renderer a job renders with, and where that choice comes from."""
    if j is None:
        return ""
    if j.get("engine_set"):
        return ENGINE_NAMES.get(j["engine_set"], j["engine_set"])
    if S.prefs.get("engine"):
        return ENGINE_NAMES.get(S.prefs["engine"], S.prefs["engine"]) + " (Queue)"
    saved = scene_engine(j)
    return (ENGINE_NAMES.get(saved, saved) + " (Default)") if saved else ""


class BLENDA4D_RenderQueueProps(bpy.types.PropertyGroup):
    rows: bpy.props.CollectionProperty(type=BLENDA4D_RQRow)
    engine: bpy.props.EnumProperty(name="Renderer", items=_engine_list, get=_engine_get, set=_engine_set,
                                   description="Render every job with this renderer (Render Engine in Blender), or "
                                               "with the one each scene was saved with")
    output: bpy.props.StringProperty(name="Output File", subtype="FILE_PATH", get=_path_get("output"), set=_path_set("output"),
                                     description="Where the selected jobs save their images; empty keeps the scene's own "
                                                 "save path (Output Path in Blender)")
    multipass: bpy.props.StringProperty(name="Multi-Pass File", subtype="FILE_PATH", get=_path_get("multipass"),
                                        set=_path_set("multipass"),
                                        description="Also save every render pass of each frame in one multilayer EXR here")
    log: bpy.props.StringProperty(name="Log", subtype="FILE_PATH", get=_path_get("log"), set=_path_set("log"),
                                  description="The text file the selected jobs write their log to")
    auto_rename: bpy.props.BoolProperty(name="Auto Rename", get=_auto_get, set=_auto_set,
                                        description="When a job above saves to the same place, add this job's place in "
                                                    "the list to its file names so nothing is overwritten")
    tab: bpy.props.EnumProperty(name="Page", items=[("BASIC", "Basic", "The selected job's details, progress and settings"),
                                                    ("LOG", "Log", "The selected job's log")],)


# --- drawing --------------------------------------------------------------------------------------------------------------
def _thumb(j):
    """The selected job's last frame as a small picture (a Blender preview of the file)."""
    if j is None or not j["last"] or not os.path.exists(j["last"]):
        return 0
    if _previews[0] is None:
        from bpy.utils import previews
        _previews[0] = previews.new()
    key = f"{j['last']}:{os.path.getmtime(j['last'])}"
    pc = _previews[0]
    if key not in pc:
        try:
            pc.load(key, j["last"], "IMAGE")
        except (KeyError, RuntimeError):
            return 0
    return pc[key].icon_id


def _cells(layout, shares):
    """One row split into cells of these shares of its width."""
    out, rest, row = [], 1.0, layout
    for share in shares[:-1]:
        sp = row.split(factor=min(1.0, share / max(rest, 1e-6)), align=True)
        out.append(sp.row(align=True))
        row = sp
        rest -= share
    out.append(row.row(align=True))
    return out


def _bar(layout, context):
    row = layout.row(align=False)
    sub = row.row(align=True)
    sub.alignment = "LEFT"
    for key, label in (("file", "File"), ("jobs", "Jobs"), ("showfilter", "Show/Filter")):
        sub.menu(f"BLENDA4D_MT_rq_{key}", text=label)
    row.separator_spacer()
    row.operator(BLENDA4D_OT_rq_cmd.bl_idname, text="", icon="FULLSCREEN_ENTER" if S.compact else "FULLSCREEN_EXIT",
                 depress=S.compact).cmd = "compact"


TOOLS = ((("open", "FILE_FOLDER", "Open"), ("add_current", "ADD", "Add Current Scene")),
         (("start", "PLAY", "Start"), ("stop", "PAUSE", "Stop")),
         (("delete", "X", "Remove"), ("delete_all", "TRASH", "Remove All"), ("edit", "FILE_BLEND", "Edit Scene")),
         (("open_viewer", "IMAGE", "Render Viewer"), ("show_image", "FILEBROWSER", "Show Image")))


COLOURED = {"start": "play__queue", "delete": "x__queue"}      # Start green, Remove red (tools/tint_icons.py)


def coloured(cmd):
    """icon_value of the command's coloured icon, or 0 (Blender's plain icon is used)."""
    from . import icons
    p = icons._load().get(COLOURED.get(cmd, ""))
    return p.icon_id if p is not None else 0


def _toolbar(layout):
    row = layout.row(align=False)
    for group in TOOLS:
        g = row.row(align=True)
        for cmd, icon, _label in group:
            c = g.row(align=True)
            c.enabled = enabled_cmd(cmd)
            c.scale_x = 1.3
            if cmd == "open":
                c.operator(BLENDA4D_OT_rq_open.bl_idname, text="", icon=icon)
            elif cmd == "add_current":
                c.operator(BLENDA4D_OT_rq_add_current.bl_idname, text="", icon=icon)
            elif cmd == "edit":
                c.operator(BLENDA4D_OT_rq_edit.bl_idname, text="", icon=icon)
            elif coloured(cmd):
                c.operator(BLENDA4D_OT_rq_cmd.bl_idname, text="", icon_value=coloured(cmd)).cmd = cmd
            else:
                c.operator(BLENDA4D_OT_rq_cmd.bl_idname, text="", icon=icon).cmd = cmd
        row.separator(factor=1.5)
    row.separator_spacer()
    eng = row.row(align=True)
    eng.alignment = "RIGHT"
    eng.label(text="Renderer")
    sub = eng.row(align=True)
    sub.ui_units_x = 7
    sub.prop(bpy.context.window_manager.b4d_rq, "engine", text="")


def _list(layout):
    box = layout.column(align=True)
    head = _cells(box.box().row(), [c[1] for c in COLUMNS])
    for cell, (title, _w) in zip(head, COLUMNS):
        cell.label(text=title)
    outs = effective_outputs()
    body = box.box().column(align=True)
    if not S.jobs:
        body.label(text="File > Open... or Add Current Scene puts a saved scene in the queue.")
        return
    for pos, j in enumerate(S.jobs, 1):
        cells = _cells(body.row(align=True), [c[1] for c in COLUMNS])
        sel = j["id"] in S.selected
        cells[0].label(text=str(pos))
        cells[1].operator(BLENDA4D_OT_rq_enable.bl_idname, text="", emboss=False,
                          icon="CHECKBOX_HLT" if j["enabled"] else "CHECKBOX_DEHLT").jid = j["id"]
        name = os.path.basename(j["file"])
        rows = bpy.context.window_manager.b4d_rq.rows
        if pos - 1 < len(rows) and rows[pos - 1].jid == j["id"]:
            cells[2].prop(rows[pos - 1], "sel", text=name, toggle=True, emboss=sel)
        else:
            cells[2].operator(BLENDA4D_OT_rq_pick.bl_idname, text=name, depress=sel, emboss=sel).jid = j["id"]
        value, icon = dot(j)                         # the mark and its word: Done, In progress, Failed, Stopped, Waiting
        word = STATUS.get(j["status"], j["status"])
        st = cells[3].row(align=True)                # the mark (its tooltip explains the marks), then the word
        if value:
            st.operator(BLENDA4D_OT_rq_result.bl_idname, text="", icon_value=value, emboss=False).jid = j["id"]
        else:
            st.operator(BLENDA4D_OT_rq_result.bl_idname, text="", icon=icon, emboss=False).jid = j["id"]
        st.label(text=word)
        cells[4].label(text=variation_label(j))
        cells[5].label(text=camera_label(j))
        cells[6].label(text=rset_label(j))
        cells[7].label(text=engine_label(j))
        if j["status"] == "progress":                # while it renders the Message is its progress: frame and count
            fr = j["frames"]
            frame = fr[j["done"]] if j["done"] < len(fr) else (j["last_frame"] if j["last_frame"] is not None else "")
            cells[8].progress(factor=j["done"] / j["total"] if j["total"] else 0.0,
                              text=f"Frame {frame}   {j['done']} of {j['total']}")
            continue
        msg = cells[8].row()
        msg.alert = j["status"] == "error"
        msg.label(text=j["message"] if j["message"] else os.path.basename(outs.get(j["id"], "")))


def _line(col, label, text, alert=False):
    sp = col.split(factor=0.3)
    a = sp.row()
    a.alignment = "RIGHT"
    a.label(text=label)
    b = sp.row()
    b.alert = alert
    b.label(text=text)


def _basic(layout, context, j):
    props = context.window_manager.b4d_rq
    top = layout.row()
    pic = top.column()
    pic.ui_units_x = 7
    icon = _thumb(j) if j else 0
    if icon:
        pic.template_icon(icon_value=icon, scale=6.0)
    else:
        b = pic.box()
        for _i in range(5):
            b.label(text="")
    info = top.column(align=True)
    outs = effective_outputs()
    if j:
        pos = next((i for i, o in enumerate(S.jobs, 1) if o["id"] == j["id"]), 0)
        on = [o for o in S.jobs if o["enabled"]]
        order = next((i for i, o in enumerate(on, 1) if o["id"] == j["id"]), 0)
        jobs_text = f"Pos. {pos} of {len(S.jobs)} (job {order} of {len(on)} to render)" if order else \
            f"Pos. {pos} of {len(S.jobs)} ({'done' if j['status'] == 'finished' else 'Render is off'})"
    for label, text in (("Jobs:", jobs_text if j else ""), ("Message:", j["message"] if j else ""),
                        ("File:", os.path.basename(j["file"]) if j else ""), ("Added to Queue:", j["added"] if j else ""),
                        ("Output File:", os.path.basename(j["last"] or outs.get(j["id"], "")) if j else ""),
                        ("Multi-Pass File:", os.path.basename(j["multipass"]) if j else "")):
        _line(info, label, text, alert=label == "Message:" and bool(j and j["status"] == "error"))
    if j and j["textures"]:
        _line(info, "Texture Errors:", ", ".join(j["textures"]), alert=True)
    layout.separator(type="LINE")
    done, total = (j["done"], j["total"]) if j else (0, 0)
    secs = j["seconds"] if j else 0
    est = secs / done * (total - done) if j and done and j["status"] == "progress" else None
    started = time.strftime("%A, %B %-d, %Y, %-I:%M:%S %p", time.localtime(j["started"])) if j and j["started"] else ""
    grid = layout.split(factor=0.6)
    left, right = grid.column(align=True), grid.column(align=True)
    _line(left, "Render Started:", started)
    _line(left, "Render Time:", clock(secs))
    _line(right, "Estimated Time:", clock(est) if est is not None else "-")
    _line(right, "Last Frame:", str(j["last_frame"]) if j and j["last_frame"] is not None else "-")
    bar = layout.column(align=True)
    frac = done / total if total else 0.0
    try:
        bar.progress(factor=frac, type="BAR", text=f"{done} / {total}")
    except (AttributeError, TypeError):
        bar.label(text=f"{done} / {total}")
    nums = bar.row()
    first = j["frames"][0] if j and j["frames"] else 0
    last = j["frames"][-1] if j and j["frames"] else 0
    a = nums.row()
    a.alignment = "LEFT"
    a.label(text=str(first))
    b = nums.row()
    b.alignment = "RIGHT"
    b.label(text=str(last))
    layout.separator(type="LINE")
    col = layout.column()
    col.enabled = j is not None
    for title, menu, text in (("Variation", BLENDA4D_MT_rq_variation.bl_idname, variation_label(j) if j else ""),
                              ("Render Setting", BLENDA4D_MT_rq_rset.bl_idname, rset_label(j) if j else ""),
                              ("Camera", BLENDA4D_MT_rq_camera.bl_idname, camera_label(j) if j else ""),
                              ("Renderer", "BLENDA4D_MT_rq_engine", engine_label(j))):
        sp = col.split(factor=0.2)
        lab = sp.row()
        lab.alignment = "RIGHT"
        lab.label(text=title)
        sp.menu(menu, text=text or " ")
    col.separator(type="LINE")
    for title, attr in (("Auto Rename", "auto_rename"), ("Output File", "output"), ("Multi-Pass File", "multipass"),
                        ("Log", "log")):
        if attr == "log":
            col.separator(type="LINE")
        sp = col.split(factor=0.2)
        lab = sp.row()
        lab.alignment = "RIGHT"
        lab.label(text=title)
        sp.prop(props, attr, text="")


def _log(layout, j):
    row = layout.row()
    row.separator_spacer()
    row.operator(BLENDA4D_OT_rq_cmd.bl_idname, text="Update", icon="FILE_REFRESH").cmd = "update_log"
    box = layout.box().column(align=True)
    if j is None:
        return
    want = {k for k, key in (("System", "log_system"), ("Render", "log_render"), ("Scene", "log_scene")) if S.prefs[key]}
    lines = [t for sec, t in j["log_lines"] if sec in want]
    if not lines:
        box.label(text="No log yet: it fills while the job renders.")
    for t in lines[-200:]:
        box.label(text=t)


def draw(layout, context):
    if not S.loaded:
        layout.label(text="Reading the queue...")
        return
    _bar(layout, context)
    _toolbar(layout)
    _list(layout)
    if S.compact:
        return
    layout.separator(type="LINE")
    tabs = layout.row()
    tabs.alignment = "LEFT"
    tabs.prop(context.window_manager.b4d_rq, "tab", expand=True)
    j = active()
    if context.window_manager.b4d_rq.tab == "BASIC":
        _basic(layout, context, j)
    else:
        _log(layout, j)


class BLENDA4D_PT_render_queue(roles.RolePanel, bpy.types.Panel):
    bl_label = "Render Queue"
    role = ROLE

    def draw(self, context):
        draw(self.layout, context)


# --- the window ------------------------------------------------------------------------------------------------------
def window():
    wm = bpy.context.window_manager
    for w in wm.windows if wm else ():
        if any(roles.role(a) == ROLE for a in w.screen.areas):
            return w
    return None


def redraw():
    w = window()
    if w:
        for a in w.screen.areas:
            a.tag_redraw()


def open_window(context):
    old = window()
    if old is not None:                          # Blender cannot bring a window to the front: open it again
        with context.temp_override(window=old):
            bpy.ops.wm.window_close()
    wm = context.window_manager
    before = {w.as_pointer() for w in wm.windows}
    bpy.ops.screen.drivers_editor_show("INVOKE_DEFAULT")       # Blender's way to open a small floating window
    win = next((w for w in wm.windows if w.as_pointer() not in before), None)
    if win is None:
        return False
    area = win.screen.areas[0]
    area.type = "PROPERTIES"
    roles.set_role(area, ROLE)

    def finish():
        if not roles.alive(area):
            return None
        try:
            roles.hide_nav(area, win)
            area.tag_redraw()
            sync_rows()
            ensure_watcher()
        except (ReferenceError, RuntimeError):
            pass
        return None
    bpy.app.timers.register(finish, first_interval=0.05)
    find_engines()
    if S.jobs:
        _ensure_timer()
    return True


class BLENDA4D_OT_render_queue(bpy.types.Operator):
    bl_idname = "blenda4d.render_queue"
    bl_label = "Render Queue"
    bl_description = "Open the Render Queue: saved scenes rendered one after the other in the background"

    def execute(self, context):
        return {"FINISHED"} if open_window(context) else {"CANCELLED"}


class BLENDA4D_OT_add_to_render_queue(bpy.types.Operator):
    bl_idname = "blenda4d.add_to_render_queue"
    bl_label = "Add to Render Queue"
    bl_description = "Add this scene, as it is saved, to the Render Queue and open the Render Queue"

    def execute(self, context):
        if bpy.ops.blenda4d.rq_add_current() != {"FINISHED"}:
            self.report({"WARNING"}, "Save the scene first: the Render Queue renders saved scenes")
            return {"CANCELLED"}
        if window() is None:
            open_window(context)
        return {"FINISHED"}


def _close_window():
    wm = bpy.context.window_manager
    for w in list(wm.windows) if wm else ():
        if any(roles.role(a) == ROLE for a in w.screen.areas):
            try:
                with bpy.context.temp_override(window=w):
                    bpy.ops.wm.window_close()
            except (RuntimeError, ReferenceError):
                pass


CLASSES = [BLENDA4D_RQRow, BLENDA4D_OT_rq_watch, BLENDA4D_OT_rq_drag, BLENDA4D_OT_rq_result, BLENDA4D_OT_rq_cmd, BLENDA4D_OT_rq_open, BLENDA4D_OT_rq_add_current, BLENDA4D_OT_rq_pick, BLENDA4D_OT_rq_enable,
           BLENDA4D_OT_rq_set, BLENDA4D_OT_rq_preset, BLENDA4D_OT_rq_edit, BLENDA4D_OT_rq_key, BLENDA4D_MT_rq_rset,
           BLENDA4D_MT_rq_camera, BLENDA4D_MT_rq_variation, BLENDA4D_MT_rq_engine, BLENDA4D_RenderQueueProps, BLENDA4D_PT_render_queue,
           BLENDA4D_OT_render_queue, BLENDA4D_OT_add_to_render_queue] + MENU_CLASSES
KEYS = (("DEL", {}, "delete"), ("X", {}, "delete"), ("BACK_SPACE", {}, "delete"), ("A", {"oskey": True}, "all"),
        ("A", {"ctrl": True}, "all"), ("UP_ARROW", {"alt": True}, "up"), ("DOWN_ARROW", {"alt": True}, "down"))


def _first_load():
    try:
        find_engines()
        if not S.loaded:
            load()
            sync_rows()
            redraw()
        ensure_watcher()
    except Exception as ex:
        S.loaded = True
        print("Blenda 4D: render queue list not read:", ex)
    return None


def register():
    roles.ROLE_FLAGS[ROLE] = FLAGS
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.WindowManager.b4d_rq = bpy.props.PointerProperty(type=BLENDA4D_RenderQueueProps)
    kc = bpy.context.window_manager.keyconfigs.addon if bpy.context.window_manager else None
    if kc:
        km = kc.keymaps.new(name="Property Editor", space_type="PROPERTIES", region_type="WINDOW")
        for key, mods, what in KEYS:
            kmi = km.keymap_items.new(BLENDA4D_OT_rq_key.bl_idname, key, "PRESS", head=True, **mods)
            kmi.properties.what = what
            _keymaps.append((km, kmi))
    atexit.unregister(_at_exit)
    atexit.register(_at_exit)
    if _drop_line[0] is None:
        _drop_line[0] = bpy.types.SpaceProperties.draw_handler_add(_draw_line, (), "WINDOW", "POST_PIXEL")
    bpy.app.timers.register(_first_load, first_interval=0.1)


def unregister():
    if S.proc is not None:
        stop("Stopped when Blenda mode was switched off")
    for proc in S.probes.values():
        _kill(proc)
    S.probes.clear()
    S.loaded = False
    D.clear()
    W["window"] = 0
    if _drop_line[0] is not None:
        bpy.types.SpaceProperties.draw_handler_remove(_drop_line[0], "WINDOW")
        _drop_line[0] = None
    for t in (_poll, _first_load):
        if bpy.app.timers.is_registered(t):
            bpy.app.timers.unregister(t)
    try:
        _close_window()
    except Exception as ex:
        print("Blenda 4D: render queue window not closed:", ex)
    for km, kmi in _keymaps:
        try:
            km.keymap_items.remove(kmi)
        except (ReferenceError, RuntimeError):
            pass
    _keymaps.clear()
    if _previews[0] is not None:
        from bpy.utils import previews           # not "import bpy.utils...": that makes bpy local to this function
        previews.remove(_previews[0])
        _previews[0] = None
    if hasattr(bpy.types.WindowManager, "b4d_rq"):
        del bpy.types.WindowManager.b4d_rq
    for cls in reversed(CLASSES):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
    roles.ROLE_FLAGS.pop(ROLE, None)
