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
import math
import os

import bpy
from bpy_extras import view3d_utils
from mathutils import Matrix, Quaternion, Vector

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
        self._cam = None
        self._cam_pan_distance = 10.0
        self._orig_cam = None
        self._cam_moved = False

    def _active_camera(self, context):
        rv3d = context.region_data
        sp = context.space_data
        if rv3d is None or sp is None or sp.type != "VIEW_3D" or rv3d.view_perspective != "CAMERA":
            return None
        cam = sp.camera if sp.use_local_camera else context.scene.camera
        return cam if cam is not None and cam.type == "CAMERA" else None

    def _begin_mode(self, context, event, mode, button):
        self._mode = mode
        self._active_button = button
        self._prev_x = event.mouse_x
        self._prev_y = event.mouse_y

        mouse_region_pos = (
            event.mouse_x - context.region.x,
            event.mouse_y - context.region.y,
        )

        rv3d = context.region_data
        sp = context.space_data
        cam = self._active_camera(context)
        self._cam = cam if (cam is not None and sp is not None and sp.lock_camera) else None

        if self._cam is not None:
            if self._orig_cam is None or self._orig_cam[0] != self._cam:
                self._orig_cam = (self._cam, self._cam.matrix_world.copy(), self._cam.data.ortho_scale)
            context.view_layer.update()
            rv3d.update()

        if cam is not None and self._cam is None and mode == "ORBIT":
            # Unlocked camera view: leave camera view from its exact pose and orbit around the raycast point.
            hit_point = get_raycast_point(context, mouse_region_pos, fallback_distance=self.fallback_distance)
            cam_pos, cam_rot, _cam_scale = cam.matrix_world.decompose()
            dist = max((hit_point - cam_pos).length, 0.1) if hit_point is not None else self.fallback_distance
            forward = cam_rot @ Vector((0.0, 0.0, -1.0))
            rv3d.view_perspective = "PERSP"
            rv3d.view_rotation = cam_rot
            rv3d.view_distance = dist
            rv3d.view_location = cam_pos + forward * dist
            if hit_point is not None:
                self._orbit_pivot = hit_point
            return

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
        elif mode == "PAN" and self._cam is not None:
            hit_point = get_raycast_point(
                context,
                mouse_region_pos,
                fallback_distance=self.fallback_distance,
            )
            cam_pos = self._cam.matrix_world.translation
            self._cam_pan_distance = (hit_point - cam_pos).length if hit_point is not None else self.fallback_distance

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

    def _rotate_camera_around_pivot(self, cam, pivot, dx, dy):
        cam_pos, cam_rot, cam_scale = cam.matrix_world.decompose()

        yaw_quat = Quaternion((0.0, 0.0, 1.0), -dx * self.orbit_sensitivity)
        local_x = cam_rot @ Vector((1.0, 0.0, 0.0))
        pitch_quat = Quaternion(local_x, -dy * self.orbit_sensitivity)

        delta_quat = pitch_quat @ yaw_quat
        new_rot = (delta_quat @ cam_rot).normalized()
        new_pos = pivot + (delta_quat @ (cam_pos - pivot))

        cam.matrix_world = Matrix.LocRotScale(new_pos, new_rot, cam_scale)
        self._cam_moved = True

    def _pan_camera(self, cam, dx, dy):
        cam_pos, cam_rot, cam_scale = cam.matrix_world.decompose()
        right = cam_rot @ Vector((1.0, 0.0, 0.0))
        up = cam_rot @ Vector((0.0, 1.0, 0.0))

        base_dist = cam.data.ortho_scale if cam.data.type == "ORTHO" else self._cam_pan_distance
        scale = max(base_dist, 0.1) * self.pan_sensitivity
        offset = (-right * dx * scale) + (-up * dy * scale)

        cam.matrix_world = Matrix.LocRotScale(cam_pos + offset, cam_rot, cam_scale)
        self._cam_moved = True

    def _zoom_camera_toward_target(self, cam, target, dx, dy):
        zoom_delta = (dx - dy) * self.zoom_sensitivity
        step_fraction = max(-0.25, min(0.25, zoom_delta))

        cam_pos, cam_rot, cam_scale = cam.matrix_world.decompose()

        if cam.data.type == "ORTHO":
            old_scale = max(cam.data.ortho_scale, 0.01)
            new_scale = max(0.01, old_scale * (1.0 - step_fraction))
            scale_change = 1.0 - (new_scale / old_scale)
            forward = cam_rot @ Vector((0.0, 0.0, -1.0))
            to_target = target - cam_pos
            lateral = to_target - forward * to_target.dot(forward)
            cam.data.ortho_scale = new_scale
            cam.matrix_world = Matrix.LocRotScale(cam_pos + lateral * scale_change, cam_rot, cam_scale)
            self._cam_moved = True
            return

        to_target = target - cam_pos
        dist_to_target = to_target.length
        if dist_to_target < 1e-5:
            return

        min_clearance = 0.02
        max_step_dist = max(0.0, dist_to_target - min_clearance)
        move_dist = dist_to_target * step_fraction
        if move_dist > 0.0:
            move_dist = min(move_dist, max_step_dist)

        new_pos = cam_pos + to_target.normalized() * move_dist
        cam.matrix_world = Matrix.LocRotScale(new_pos, cam_rot, cam_scale)
        self._cam_moved = True

    def _pan_camera_frame(self, region, rv3d, dx, dy):
        fac = ((math.sqrt(2.0) + rv3d.view_camera_zoom / 50.0) ** 2) / 4.0
        ox, oy = rv3d.view_camera_offset
        rv3d.view_camera_offset = (
            ox - dx / max(1.0, 2.0 * fac * region.width),
            oy - dy / max(1.0, 2.0 * fac * region.height),
        )

    def _zoom_camera_frame(self, rv3d, dx, dy):
        zoom_delta = (dx - dy) * self.zoom_sensitivity
        step_fraction = max(-0.25, min(0.25, zoom_delta))
        fac = ((math.sqrt(2.0) + rv3d.view_camera_zoom / 50.0) ** 2) / 4.0
        new_fac = max(0.05, min(200.0, fac * (1.0 + step_fraction)))
        rv3d.view_camera_zoom = max(-30.0, min(600.0, 50.0 * (2.0 * math.sqrt(new_fac) - math.sqrt(2.0))))

    def _finish_camera(self, context):
        if not self._cam_moved or self._orig_cam is None:
            return
        from . import magnify
        if not magnify.on(context.space_data):
            bpy.ops.ed.undo_push(message="Move Camera")

    def _cancel_camera(self, context):
        if self._orig_cam is None:
            return
        cam, mat, ortho_scale = self._orig_cam
        try:
            cam.matrix_world = mat
            cam.data.ortho_scale = ortho_scale
        except ReferenceError:
            pass
        if context.area is not None:
            context.area.tag_redraw()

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
            self._cancel_camera(context)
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

            if self._cam is not None:
                if self._mode == "ORBIT" and self._orbit_pivot is not None:
                    self._rotate_camera_around_pivot(self._cam, self._orbit_pivot, dx, dy)
                elif self._mode == "PAN":
                    self._pan_camera(self._cam, dx, dy)
                elif self._mode == "ZOOM" and self._zoom_target is not None:
                    self._zoom_camera_toward_target(self._cam, self._zoom_target, dx, dy)
            elif rv3d.view_perspective == "CAMERA":
                if self._mode == "PAN" and context.region is not None:
                    self._pan_camera_frame(context.region, rv3d, dx, dy)
                elif self._mode == "ZOOM":
                    self._zoom_camera_frame(rv3d, dx, dy)
            else:
                if self._mode == "ORBIT" and self._orbit_pivot is not None:
                    self._rotate_around_pivot(rv3d, self._orbit_pivot, dx, dy)
                elif self._mode == "PAN":
                    self._pan_view(rv3d, dx, dy)
                elif self._mode == "ZOOM" and self._zoom_target is not None:
                    self._zoom_toward_target(rv3d, self._zoom_target, dx, dy)

            context.area.tag_redraw()
            return {"RUNNING_MODAL"}

        if event.type == self._active_button and event.value == "RELEASE":
            self._finish_camera(context)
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
