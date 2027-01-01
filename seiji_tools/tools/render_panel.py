# SPDX-License-Identifier: GPL-3.0-or-later
"""Render Panel

Everything needed for a render in one panel: 3D View sidebar (N) > Render, or
Ctrl+Shift+F12 to pop it up anywhere.

  * Render Image / Render Animation save to disk under an automatic name, and
    never overwrite an earlier render:
        renders/<file>_<camera>_001.png
        renders/<file>_<camera>_anim_001/<file>_<camera>_0001.png
  * Queue Image / Queue Animation add the shot to the Render Queue, a separate
    window that renders a list of shots one after another (render_queue.py)
  * Draft / Preview / Final set size and quality in one click
  * Camera, size, quality, look, animation and output settings underneath are
    Blender's own settings, so they stay in step with the Properties editor

The scene's own output path is only borrowed while rendering, then put back.
"""

import os
import re

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from .. import common
from . import camera_range, render_queue

TOOL = "render_panel"
OP_RENDER = "seiji.render"
OP_POPUP = "seiji.render_popup"
OP_PRESET = "seiji.render_preset"
OP_STORE = "seiji.render_preset_store"
OP_FOLDER = "seiji.render_open_folder"
OP_LOOK = "seiji.render_look_through"
OP_USE_VIEW = "seiji.render_use_view_camera"

SHORTCUTS = (("Screen", OP_POPUP),)

# id, label, resolution %, Cycles samples, Cycles noise threshold, EEVEE samples
PRESETS = (
    ("draft", "Draft", 50, 64, 0.1, 16),
    ("preview", "Preview", 75, 128, 0.03, 32),
    ("final", "Final", 100, 256, 0.01, 64),
)
PRESET_ITEMS = [(p[0], p[1], "") for p in PRESETS]


def _preset_props():
    props = {}
    for pid, _label, size, samples, noise, eevee in PRESETS:
        props[pid + "_size"] = IntProperty(
            name="Size", default=size, min=1, soft_max=100, max=400, subtype='PERCENTAGE')
        props[pid + "_samples"] = IntProperty(name="Cycles Samples", default=samples, min=1)
        props[pid + "_noise"] = FloatProperty(
            name="Noise Threshold", default=noise, min=0.0, max=1.0, precision=3, step=1)
        props[pid + "_eevee"] = IntProperty(name="EEVEE Samples", default=eevee, min=1)
    return props


PREFS = _preset_props()


def draw_prefs(layout, prefs):
    """Preset values as a small table on the suite preferences page."""
    grid = layout.grid_flow(row_major=True, columns=5, even_columns=True, align=True)
    for text in ("Preset", "Size", "Cycles Samples", "Noise Threshold", "EEVEE Samples"):
        grid.label(text=text)
    for pid, label, *_rest in PRESETS:
        grid.label(text=label)
        for name in ("size", "samples", "noise", "eevee"):
            grid.prop(prefs, f"{TOOL}_{pid}_{name}", text="")


# ---------------------------------------------------------------------------
# Presets
# ---------------------------------------------------------------------------

def preset_values(context, pid):
    row = next(p for p in PRESETS if p[0] == pid)
    names = ("size", "samples", "noise", "eevee")
    return {n: common.tool_pref(context, TOOL, f"{pid}_{n}", d) for n, d in zip(names, row[2:])}


def current_values(scene):
    values = {"size": scene.render.resolution_percentage}
    if scene.render.engine == 'CYCLES':
        values["samples"] = scene.cycles.samples
        values["noise"] = scene.cycles.adaptive_threshold if scene.cycles.use_adaptive_sampling else 0.0
    elif scene.render.engine != 'BLENDER_WORKBENCH':
        values["eevee"] = scene.eevee.taa_render_samples
    return values


def preset_matches(context, scene, pid):
    want = preset_values(context, pid)
    return all(abs(want[k] - v) < 1e-5 for k, v in current_values(scene).items())


def apply_preset(context, scene, pid):
    values = preset_values(context, pid)
    scene.render.resolution_percentage = values["size"]
    if scene.render.engine == 'CYCLES':
        scene.cycles.samples = values["samples"]
        scene.cycles.use_adaptive_sampling = values["noise"] > 0.0
        if values["noise"] > 0.0:
            scene.cycles.adaptive_threshold = values["noise"]
    elif scene.render.engine != 'BLENDER_WORKBENCH':
        scene.eevee.taa_render_samples = values["eevee"]


# ---------------------------------------------------------------------------
# Output naming
# ---------------------------------------------------------------------------

def output_folder(scene):
    return bpy.path.abspath(scene.seiji_render_folder or "//renders")


def needs_saved_file(scene):
    folder = scene.seiji_render_folder or "//renders"
    return scene.seiji_render_auto and folder.startswith("//") and not bpy.data.filepath


def base_name(scene):
    blend = os.path.splitext(os.path.basename(bpy.data.filepath))[0] or "untitled"
    camera = scene.camera.name if scene.camera else "NoCamera"
    return bpy.path.clean_name(f"{blend}_{camera}")


def next_path(scene, animation):
    """Output path for the next render, numbered after what is on disk."""
    folder = output_folder(scene)
    base = base_name(scene)
    stem = base + ("_anim_" if animation else "_")
    pattern = re.compile(re.escape(stem) + r"(\d{3,})(?:\.\w+)?$", re.IGNORECASE)
    number = 0
    try:
        for name in os.listdir(folder):
            match = pattern.match(name)
            if match:
                number = max(number, int(match.group(1)))
    except OSError:
        pass  # no renders yet
    path = os.path.join(folder, f"{stem}{number + 1:03d}")
    if animation:
        return os.path.join(path, base + "_####")
    return path


_borrowed = {}  # set while a render uses our path instead of the scene's


def _give_back():
    """Timer: put the scene's own output path back once the render is over."""
    if bpy.app.is_job_running('RENDER'):
        return 0.5
    scene = bpy.data.scenes.get(_borrowed.get("scene", ""))
    if scene is not None and scene.render.filepath == _borrowed["ours"]:
        scene.render.filepath = _borrowed["original"]
    _borrowed.clear()
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()
    return None


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

class SEIJI_OT_render(bpy.types.Operator):
    """Render with the active camera and save the result to disk"""
    bl_idname = OP_RENDER
    bl_label = "Render and Save"

    animation: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        if properties.animation:
            return "Render the frame range and save it to disk"
        return "Render the current frame and save it to disk"

    @classmethod
    def poll(cls, context):
        if bpy.app.is_job_running('RENDER') or _borrowed:
            cls.poll_message_set("A render is already running")
            return False
        if context.scene.camera is None:
            cls.poll_message_set("The scene has no camera")
            return False
        return True

    def execute(self, context):
        scene = context.scene
        if not self.animation and scene.render.is_movie_format:
            self.report({'ERROR'}, "Output is set to video. Pick an image format to save a still")
            return {'CANCELLED'}
        if needs_saved_file(scene):
            self.report({'ERROR'}, "Save the .blend first, so renders have a folder to go in")
            return {'CANCELLED'}

        if scene.seiji_render_auto:
            original = scene.render.filepath
            scene.render.filepath = next_path(scene, self.animation)
            _borrowed.update(scene=scene.name, original=original, ours=scene.render.filepath)
        try:
            if self.animation:
                start, end = camera_range.render_range(scene)
                result = bpy.ops.render.render('INVOKE_DEFAULT', animation=True, frame_start=start, frame_end=end)
            else:
                result = bpy.ops.render.render('INVOKE_DEFAULT', write_still=True)
        except RuntimeError as ex:
            result = {'CANCELLED'}
            self.report({'ERROR'}, str(ex).strip())
        if _borrowed:
            if 'CANCELLED' in result:
                _give_back()
            else:
                bpy.app.timers.register(_give_back, first_interval=1.0)
        return {'CANCELLED'} if 'CANCELLED' in result else {'FINISHED'}


class SEIJI_OT_render_popup(bpy.types.Operator):
    """Open the render panel at the mouse"""
    bl_idname = OP_POPUP
    bl_label = "Render Panel"

    def execute(self, context):
        return bpy.ops.wm.call_panel(name="VIEW3D_PT_seiji_render", keep_open=True)


class SEIJI_OT_render_preset(bpy.types.Operator):
    """Set render size and quality from this preset"""
    bl_idname = OP_PRESET
    bl_label = "Apply Render Preset"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    preset: EnumProperty(items=PRESET_ITEMS)

    @classmethod
    def description(cls, context, properties):
        v = preset_values(context, properties.preset)
        return (f"{v['size']}% size. Cycles: {v['samples']} samples, noise threshold "
                f"{v['noise']:.3g}. EEVEE: {v['eevee']} samples")

    def execute(self, context):
        apply_preset(context, context.scene, self.preset)
        return {'FINISHED'}


class SEIJI_OT_render_preset_store(bpy.types.Operator):
    """Overwrite this preset with the current size and quality. Used in every file"""
    bl_idname = OP_STORE
    bl_label = "Store Render Preset"
    bl_options = {'INTERNAL'}

    preset: EnumProperty(items=PRESET_ITEMS)

    def execute(self, context):
        prefs = common.get_prefs(context)
        if prefs is None:
            return {'CANCELLED'}
        for name, value in current_values(context.scene).items():
            setattr(prefs, f"{TOOL}_{self.preset}_{name}", value)
        context.preferences.is_dirty = True
        self.report({'INFO'}, f"Current settings stored as {self.preset.title()}")
        return {'FINISHED'}


class SEIJI_OT_render_open_folder(bpy.types.Operator):
    """Open the folder renders are saved in"""
    bl_idname = OP_FOLDER
    bl_label = "Open Render Folder"

    def execute(self, context):
        scene = context.scene
        if scene.seiji_render_auto:
            folder = output_folder(scene)
        else:
            folder = os.path.dirname(bpy.path.abspath(scene.render.filepath))
        if needs_saved_file(scene) or not os.path.isdir(folder):
            self.report({'INFO'}, "Nothing has been rendered there yet")
            return {'CANCELLED'}
        return bpy.ops.wm.path_open(filepath=folder)


class SEIJI_OT_render_look_through(bpy.types.Operator):
    """Look through the render camera in this viewport"""
    bl_idname = OP_LOOK
    bl_label = "Look Through Render Camera"

    @classmethod
    def poll(cls, context):
        return context.scene.camera is not None and context.space_data.type == 'VIEW_3D'

    def execute(self, context):
        space = context.space_data
        if space.use_local_camera and space.camera != context.scene.camera:
            space.use_local_camera = False
        common.set_camera_view(context, True)
        return {'FINISHED'}


class SEIJI_OT_render_use_view_camera(bpy.types.Operator):
    """Render with the camera this viewport is locked to"""
    bl_idname = OP_USE_VIEW
    bl_label = "Render This View's Camera"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    def execute(self, context):
        context.scene.camera = context.space_data.camera
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

class VIEW3D_MT_seiji_render_store(bpy.types.Menu):
    bl_label = "Store Current Settings As"

    def draw(self, context):
        for pid, label, *_rest in PRESETS:
            self.layout.operator(OP_STORE, text=label).preset = pid


def _section(layout, name, label, flat, closed=False):
    """Collapsible section; None when closed. Popups show everything open."""
    if flat:
        layout.separator(factor=0.5)
        layout.label(text=label)
        body = layout.column()
    else:
        header, body = layout.panel("VIEW3D_PT_seiji_render_" + name, default_closed=closed)
        header.label(text=label)
        if body is None:
            return None
    body.use_property_split = True
    body.use_property_decorate = False
    return body


def _draw_camera(body, context, scene):
    space = context.space_data
    in_view = space is not None and space.type == 'VIEW_3D'
    row = body.row(align=True)
    row.use_property_split = False
    row.prop(scene, "camera", text="")
    if in_view:
        row.operator(OP_LOOK, text="", icon='VIEW_CAMERA')
        if space.use_local_camera and space.camera and space.camera != scene.camera:
            body.operator(OP_USE_VIEW, text=f"Use This View: {space.camera.name}", icon='CAMERA_DATA')
    if scene.camera is None or scene.camera.type != 'CAMERA':
        return
    cam = scene.camera.data
    if cam.type == 'ORTHO':
        body.prop(cam, "ortho_scale")
    elif cam.type == 'PERSP':
        body.prop(cam, "lens")
    body.prop(cam.dof, "use_dof", text="Depth of Field")
    if cam.dof.use_dof:
        col = body.column(align=True)
        col.prop(cam.dof, "focus_object", text="Focus On")
        if cam.dof.focus_object is None:
            col.prop(cam.dof, "focus_distance", text="Distance")
        col.prop(cam.dof, "aperture_fstop", text="F-Stop")


def _draw_size(body, scene):
    r = scene.render
    col = body.column(align=True)
    col.prop(r, "resolution_x", text="Width")
    col.prop(r, "resolution_y", text="Height")
    col.prop(r, "resolution_percentage", text="Scale")
    scale = r.resolution_percentage / 100
    row = body.row()
    row.alignment = 'RIGHT'
    row.active = False
    row.label(text=f"Renders at {int(r.resolution_x * scale)} x {int(r.resolution_y * scale)}")
    body.prop(r, "use_border", text="Region Only")
    if r.use_border:
        body.prop(r, "use_crop_to_border", text="Crop to Region")


def _draw_quality(body, scene):
    r = scene.render
    body.prop(r, "engine")
    if r.engine == 'CYCLES':
        cy = scene.cycles
        body.prop(cy, "device")
        col = body.column(align=True)
        col.prop(cy, "samples", text="Max Samples")
        row = col.row(align=True, heading="Noise Threshold")
        row.prop(cy, "use_adaptive_sampling", text="")
        sub = row.row(align=True)
        sub.active = cy.use_adaptive_sampling
        sub.prop(cy, "adaptive_threshold", text="")
        col.prop(cy, "time_limit")
        body.prop(cy, "use_denoising", text="Denoise")
        if cy.use_denoising:
            body.prop(cy, "denoiser", text="Denoiser")
            if cy.denoiser == 'OPENIMAGEDENOISE' and hasattr(cy, "denoising_use_gpu"):
                body.prop(cy, "denoising_use_gpu", text="Denoise on GPU")
    elif r.engine != 'BLENDER_WORKBENCH':
        body.prop(scene.eevee, "taa_render_samples", text="Samples")
        if hasattr(scene.eevee, "use_raytracing"):
            body.prop(scene.eevee, "use_raytracing", text="Raytracing")
    col = body.column()
    col.prop(r, "film_transparent", text="Transparent")
    col.prop(r, "use_motion_blur", text="Motion Blur")
    if r.engine == 'CYCLES':
        col.prop(r, "use_persistent_data", text="Persistent Data")


def _draw_look(body, scene):
    view = scene.view_settings
    body.prop(view, "view_transform", text="View")
    body.prop(view, "look")
    body.prop(view, "exposure")
    body.prop(view, "gamma")


def _draw_animation(body, scene):
    col = body.column(align=True)
    camera_range.draw_range_fields(col, scene)
    col.prop(scene, "frame_step", text="Step")
    body.prop(scene.render, "fps", text="Frame Rate")


def _draw_output(body, scene):
    r = scene.render
    body.prop(scene, "seiji_render_auto")
    if scene.seiji_render_auto:
        body.prop(scene, "seiji_render_folder")
    else:
        body.prop(r, "filepath", text="Path")
    body.template_image_settings(r.image_settings, color_management=False)


class VIEW3D_PT_seiji_render(bpy.types.Panel):
    bl_label = "Render"
    bl_idname = "VIEW3D_PT_seiji_render"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Render"
    bl_ui_units_x = 16

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        r = scene.render
        flat = self.is_popover

        col = layout.column(align=True)
        row = col.row(align=True)
        row.scale_y = 1.6
        row.operator(OP_RENDER, text="Render Image", icon='RENDER_STILL').animation = False
        row.operator(OP_RENDER, text="Animation", icon='RENDER_ANIMATION').animation = True
        row = col.row(align=True)
        row.operator("render.view_show", text="Last Render", icon='IMAGE_DATA')
        row.operator(OP_FOLDER, text="Open Folder", icon='FILE_FOLDER')
        render_queue.draw(layout.column(align=True), context.scene)
        camera_range.draw_render_range(layout, context.scene)

        notes = layout.column(align=True)
        if scene.camera is None:
            notes.label(text="Pick a camera to render", icon='ERROR')
        if needs_saved_file(scene):
            notes.label(text="Save the .blend before rendering", icon='ERROR')
        elif scene.seiji_render_auto and scene.camera is not None:
            sub = notes.column()
            sub.active = False
            sub.label(text=f"{base_name(scene)}_###")
        if r.use_border and not common.region_is_full_frame(r):
            notes.label(text="Only the render region will render", icon='INFO')

        row = layout.row(align=True)
        row.scale_y = 1.2
        for pid, label, *_rest in PRESETS:
            row.operator(OP_PRESET, text=label,
                         depress=preset_matches(context, scene, pid)).preset = pid
        row.menu("VIEW3D_MT_seiji_render_store", text="", icon='DOWNARROW_HLT')

        body = _section(layout, "camera", "Camera", flat)
        if body:
            _draw_camera(body, context, scene)
        body = _section(layout, "size", "Size", flat)
        if body:
            _draw_size(body, scene)
        body = _section(layout, "quality", "Quality", flat)
        if body:
            _draw_quality(body, scene)
        body = _section(layout, "look", "Look", flat, closed=True)
        if body:
            _draw_look(body, scene)
        body = _section(layout, "animation", "Animation Range", flat, closed=True)
        if body:
            _draw_animation(body, scene)
        body = _section(layout, "output", "Output", flat, closed=True)
        if body:
            _draw_output(body, scene)


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

classes = (
    SEIJI_OT_render,
    SEIJI_OT_render_popup,
    SEIJI_OT_render_preset,
    SEIJI_OT_render_preset_store,
    SEIJI_OT_render_open_folder,
    SEIJI_OT_render_look_through,
    SEIJI_OT_render_use_view_camera,
    VIEW3D_MT_seiji_render_store,
    VIEW3D_PT_seiji_render,
)

_keymaps = []
_state = {"classes": [], "props": False}


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
        _state["classes"].append(cls)
    render_queue.register()

    bpy.types.Scene.seiji_render_auto = BoolProperty(
        name="Name Automatically", default=True,
        description="Save renders as file, camera and a number, never overwriting an earlier one. "
                    "When off, Blender's own output path is used")
    extra = {'PATH_SUPPORTS_BLEND_RELATIVE'} if bpy.app.version >= (4, 5, 0) else set()
    bpy.types.Scene.seiji_render_folder = StringProperty(
        name="Folder", default="//renders", subtype='DIR_PATH', options=extra,
        description="Where renders are saved. // is the folder the .blend is in")
    _state["props"] = True

    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:
        km = kc.keymaps.new(name="Screen", space_type='EMPTY')
        kmi = km.keymap_items.new(OP_POPUP, 'F12', 'PRESS', ctrl=True, shift=True)
        _keymaps.append((km, kmi))


def unregister():
    for km, kmi in _keymaps:
        km.keymap_items.remove(kmi)
    _keymaps.clear()

    if bpy.app.timers.is_registered(_give_back):
        bpy.app.timers.unregister(_give_back)
    if _borrowed and not bpy.app.is_job_running('RENDER'):
        _give_back()

    if _state["props"]:
        del bpy.types.Scene.seiji_render_folder
        del bpy.types.Scene.seiji_render_auto
        _state["props"] = False

    render_queue.unregister()
    for cls in reversed(_state["classes"]):
        bpy.utils.unregister_class(cls)
    _state["classes"].clear()
