# SPDX-License-Identifier: GPL-3.0-or-later
"""Blenda 4D's motion-design keys, offered as a key map in Preferences > Keymap.

The key map itself is a key configuration preset (keymap_preset/presets/keyconfig/Blenda_4D.py), the same kind of
file as Blender's own "Blender" and "Industry Compatible" presets. While Blenda mode is on, its folder is a preset
folder, so "Blenda 4D" is listed in Preferences > Keymap next to Blender's presets.

Turning Blenda mode on also switches to the Blenda 4D key map (as the layout's keys belong to the layout); the
Blender switch puts back the key map that was chosen before. Choosing another key map in Preferences while Blenda
mode is on is respected: the Blender switch then leaves that choice alone. With "Use the Blenda 4D Key Map" off in
the add-on's preferences, the key map is never switched."""
import json
import os

import bpy
from bpy_extras import view3d_utils
from mathutils import Quaternion, Vector

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "keymap_preset")
NAME = "Blenda_4D"                          # file name = key configuration name; listed as "Blenda 4D"
PRESET = os.path.join(ROOT, "presets", "keyconfig", NAME + ".py")
DEFAULT = "Blender"
_state = {"path": False, "op": False}


def get_raycast_point(context, mouse_region_pos, fallback_distance=10.0):
    """Cast a ray from the 2D mouse position in the active 3D region."""
    region = context.region
    rv3d = context.region_data
    depsgraph = context.evaluated_depsgraph_get()

    if region is None or rv3d is None:
        return None

    ray_origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, mouse_region_pos)
    ray_direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, mouse_region_pos).normalized()

    hit, location, _normal, _index, _obj, _matrix = context.scene.ray_cast(
        depsgraph,
        ray_origin,
        ray_direction,
    )

    if hit:
        return location

    return ray_origin + ray_direction * fallback_distance


def get_camera_position(rv3d):
    """Compute world-space camera position from RegionView3D."""
    forward = rv3d.view_rotation @ Vector((0.0, 0.0, -1.0))
    return rv3d.view_location - forward * rv3d.view_distance


_EVENT_MODES = {
    "LEFTMOUSE": "ORBIT",
    "MIDDLEMOUSE": "PAN",
    "RIGHTMOUSE": "ZOOM",
    "ONE": "PAN",
    "TWO": "ZOOM",
    "THREE": "ORBIT",
}


class BLENDA4D_OT_raycast_navigation(bpy.types.Operator):
    """Viewport navigation with raycast orbit, pan, and raycast zoom"""
    bl_idname = "blenda4d.raycast_navigation"
    bl_label = "Blenda 4D Raycast Navigation"
    bl_options = {"BLOCKING", "GRAB_CURSOR"}

    mode: bpy.props.EnumProperty(
        name="Mode",
        items=[
            ("AUTO", "Auto", "Choose navigation mode from the triggering key or mouse button"),
            ("PAN", "Pan", "Pan the viewport"),
            ("ZOOM", "Zoom", "Zoom toward the point under the pointer"),
            ("ORBIT", "Orbit", "Orbit around the point under the pointer"),
        ],
        default="AUTO",
    )

    orbit_sensitivity: bpy.props.FloatProperty(
        name="Orbit Sensitivity",
        default=0.005,
        min=0.0005,
        max=0.05,
    )

    pan_sensitivity: bpy.props.FloatProperty(
        name="Pan Sensitivity",
        default=0.0022,
        min=0.0001,
        max=0.02,
    )

    zoom_sensitivity: bpy.props.FloatProperty(
        name="Zoom Sensitivity",
        default=0.008,
        min=0.0005,
        max=0.05,
    )

    fallback_distance: bpy.props.FloatProperty(
        name="Fallback Distance",
        default=10.0,
        min=0.1,
        max=1000.0,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._mode = "NONE"
        self._active_button = None
        self._prev_x = 0
        self._prev_y = 0
        self._orbit_pivot = None
        self._zoom_target = None

    def _begin_mode(self, context, event, mode, button):
        self._mode = mode
        self._active_button = button
        self._prev_x = event.mouse_x
        self._prev_y = event.mouse_y

        mouse_region_pos = (
            event.mouse_x - context.region.x,
            event.mouse_y - context.region.y,
        )

        if mode == "ORBIT":
            hit_point = get_raycast_point(
                context,
                mouse_region_pos,
                fallback_distance=self.fallback_distance,
            )
            if hit_point is not None:
                self._orbit_pivot = hit_point
        elif mode == "ZOOM":
            hit_point = get_raycast_point(
                context,
                mouse_region_pos,
                fallback_distance=self.fallback_distance,
            )
            if hit_point is not None:
                self._zoom_target = hit_point

    def _rotate_around_pivot(self, rv3d, pivot, dx, dy):
        if rv3d.lock_rotation:
            return
        cam_pos = get_camera_position(rv3d)

        yaw_quat = Quaternion((0.0, 0.0, 1.0), -dx * self.orbit_sensitivity)
        local_x = rv3d.view_rotation @ Vector((1.0, 0.0, 0.0))
        pitch_quat = Quaternion(local_x, -dy * self.orbit_sensitivity)

        delta_quat = pitch_quat @ yaw_quat
        new_rotation = (delta_quat @ rv3d.view_rotation).normalized()

        new_cam_pos = pivot + (delta_quat @ (cam_pos - pivot))
        new_distance = max((pivot - new_cam_pos).length, 0.001)
        new_forward = new_rotation @ Vector((0.0, 0.0, -1.0))

        rv3d.view_rotation = new_rotation
        rv3d.view_distance = new_distance
        rv3d.view_location = new_cam_pos + new_forward * new_distance

    def _pan_view(self, rv3d, dx, dy):
        right = rv3d.view_rotation @ Vector((1.0, 0.0, 0.0))
        up = rv3d.view_rotation @ Vector((0.0, 1.0, 0.0))

        scale = max(rv3d.view_distance, 0.1) * self.pan_sensitivity
        offset = (-right * dx * scale) + (-up * dy * scale)

        rv3d.view_location += offset

    def _zoom_toward_target(self, rv3d, target, dx, dy):
        zoom_delta = (dx - dy) * self.zoom_sensitivity
        step_fraction = max(-0.25, min(0.25, zoom_delta))

        if rv3d.view_perspective == "ORTHO":
            old_distance = max(rv3d.view_distance, 0.01)
            new_distance = max(0.01, old_distance * (1.0 - step_fraction))
            scale_change = 1.0 - (new_distance / old_distance)
            forward = rv3d.view_rotation @ Vector((0.0, 0.0, -1.0))
            to_target = target - rv3d.view_location
            lateral = to_target - forward * to_target.dot(forward)
            rv3d.view_location += lateral * scale_change
            rv3d.view_distance = new_distance
            return

        cam_pos = get_camera_position(rv3d)
        to_target = target - cam_pos
        dist_to_target = to_target.length

        if dist_to_target < 1e-5:
            return

        min_clearance = 0.02
        max_step_dist = max(0.0, dist_to_target - min_clearance)
        move_dist = dist_to_target * step_fraction

        if move_dist > 0.0:
            move_dist = min(move_dist, max_step_dist)

        delta_cam = to_target.normalized() * move_dist
        new_cam_pos = cam_pos + delta_cam
        new_view_location = rv3d.view_location + delta_cam

        forward = rv3d.view_rotation @ Vector((0.0, 0.0, -1.0))
        new_view_distance = max(0.01, (new_view_location - new_cam_pos).dot(forward))

        rv3d.view_location = new_view_location
        rv3d.view_distance = new_view_distance

    def invoke(self, context, event):
        if context.area is None or context.area.type != "VIEW_3D" or context.region is None or context.region_data is None:
            return {"CANCELLED"}

        mode = self.mode if self.mode != "AUTO" else _EVENT_MODES.get(event.type)
        if mode is None:
            return {"CANCELLED"}

        self._begin_mode(context, event, mode, event.type)
        context.window_manager.modal_handler_add(self)
        return {"RUNNING_MODAL"}

    def modal(self, context, event):
        rv3d = context.region_data
        if rv3d is None or context.area is None:
            return {"CANCELLED"}

        if event.type == "ESC" and event.value == "PRESS":
            return {"CANCELLED"}

        if event.alt and event.value == "PRESS" and event.type in ("LEFTMOUSE", "MIDDLEMOUSE", "RIGHTMOUSE"):
            self._begin_mode(context, event, _EVENT_MODES[event.type], event.type)
            return {"RUNNING_MODAL"}

        if event.value == "PRESS" and not event.is_repeat and event.type in ("ONE", "TWO", "THREE"):
            self._begin_mode(context, event, _EVENT_MODES[event.type], event.type)
            return {"RUNNING_MODAL"}

        if event.type == "MOUSEMOVE":
            dx = event.mouse_x - self._prev_x
            dy = event.mouse_y - self._prev_y
            self._prev_x = event.mouse_x
            self._prev_y = event.mouse_y

            if self._mode == "ORBIT" and self._orbit_pivot is not None:
                self._rotate_around_pivot(rv3d, self._orbit_pivot, dx, dy)
            elif self._mode == "PAN":
                self._pan_view(rv3d, dx, dy)
            elif self._mode == "ZOOM" and self._zoom_target is not None:
                self._zoom_toward_target(rv3d, self._zoom_target, dx, dy)

            context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.type == self._active_button and event.value == "RELEASE":
            return {"FINISHED"}

        return {"RUNNING_MODAL"}


def _memory_file():
    folder = bpy.utils.user_resource("CONFIG", path="blenda4d", create=True)
    return os.path.join(folder, "keymap.json")


def _read_previous():
    try:
        with open(_memory_file()) as f:
            return json.load(f).get("previous") or DEFAULT
    except (OSError, ValueError):
        return DEFAULT


def _write_previous(name):
    try:
        with open(_memory_file(), "w") as f:
            json.dump({"previous": name}, f)
    except OSError:
        pass


def _keyconfigs():
    wm = bpy.context.window_manager
    return wm.keyconfigs if wm is not None else None


def active_name():
    kcs = _keyconfigs()
    return kcs.active.name if kcs is not None and kcs.active is not None else ""


def activate(name):
    """Make the named key configuration the active one, loading its preset file if it is not loaded yet."""
    kcs = _keyconfigs()
    if kcs is None:
        return False
    path = bpy.utils.preset_find(name, "keyconfig")
    if path and bpy.utils.keyconfig_set(path):
        return True
    kc = kcs.get(name)
    if kc is not None:
        kcs.active = kc
        return True
    return False


def _wanted():
    from . import settings
    try:
        return settings.get().keys
    except (KeyError, AttributeError):
        return True


def _use_blenda_keys():
    current = active_name()
    if current == NAME or not _wanted():
        return
    # A key map other than ours is in use: remember it for the way back. (If Preferences still name ours from the
    # last session, Blender could not load it at start-up; the remembered one from then still holds.)
    if bpy.context.preferences.keymap.active_keyconfig != NAME and current:
        _write_previous(current)
    activate(NAME)


def choose_at_start():
    """With the add-on on, Blenda 4D is the key map from the start: add-ons register after Blender has loaded the saved
    key map and before it builds the splash, so switching here makes the splash's Keymap show Blenda 4D. The key map
    in use until now is remembered for the Blender switch."""
    if _keyconfigs() is not None:
        _use_blenda_keys()


def _restore_keys():
    if active_name() != NAME:
        return                               # the person picked another key map themselves: leave it
    prev = _read_previous()
    if prev == NAME or not activate(prev):
        activate(DEFAULT)


def add_preset_path():
    """Preferences > Keymap lists Blenda 4D for as long as the add-on is installed, in either mode."""
    if not _state["op"]:
        bpy.utils.register_class(BLENDA4D_OT_raycast_navigation)
        _state["op"] = True
    if not _state["path"]:
        bpy.utils.register_preset_path(ROOT)
        _state["path"] = True


def remove_preset_path():
    if _state["path"]:
        bpy.utils.unregister_preset_path(ROOT)
        _state["path"] = False
    if _state["op"]:
        bpy.utils.unregister_class(BLENDA4D_OT_raycast_navigation)
        _state["op"] = False


def register():
    add_preset_path()
    if _keyconfigs() is not None:
        _use_blenda_keys()


def unregister():
    kcs = _keyconfigs()
    # On quit Blender frees its key configurations before add-ons are switched off: touch nothing then.
    quitting = kcs is None or not bpy.context.window_manager.windows and not bpy.app.background
    if not quitting:
        _restore_keys()
        kc = kcs.get(NAME)
        if kc is not None and kcs.active != kc:
            kcs.remove(kc)
