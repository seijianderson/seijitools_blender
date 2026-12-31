# SPDX-License-Identifier: GPL-3.0-or-later
"""Lens Distortion, the fold-out section of the Cameras panel (camera_list.py)

The settings are custom properties on each camera, so they can be keyframed and
travel with the camera. A Lens Distortion node in the scene's compositor reads
them from the render camera through drivers, so renders keep working on
computers without this add-on.

The compositor does not run in Solid and Wireframe view. There the finished
viewport image is bent here, with the same formula as the node.
"""

import bpy
import gpu
from bpy.app.handlers import persistent
from bpy.props import FloatProperty, StringProperty
from bpy_extras.view3d_utils import location_3d_to_region_2d
from gpu_extras.batch import batch_for_shader

from .. import common

OP_ADD = "seiji.camera_lens_add"
OP_PRESET = "seiji.camera_lens_preset"
OP_SHOW = "seiji.camera_lens_show"
OP_REMOVE = "seiji.camera_lens_remove"

NODE = "Seiji Lens Distortion"
TREE_TAG = "seiji_lens_tree"  # on compositor trees made here

AMOUNT, FRINGE, FILL = "lens_distortion", "lens_fringing", "lens_fill_frame"
START = 0.03
PRESETS = (("Off", 0.0), ("Subtle", START), ("Strong", 0.1), ("Fisheye", 0.4), ("Pinch", -0.05))
# property, node input, value for cameras without the property
INPUTS = ((AMOUNT, "Distortion", 0.0), (FRINGE, "Dispersion", 0.0), (FILL, "Fit", 1.0))


# ---------------------------------------------------------------------------
# Camera settings
# ---------------------------------------------------------------------------

def add_settings(cam, amount=START):
    """Give the camera its settings. Values it already has are kept."""
    if AMOUNT not in cam:
        cam[AMOUNT] = float(amount)
        cam.id_properties_ui(AMOUNT).update(
            min=-0.99, max=1.0, soft_min=-0.5, soft_max=0.5, default=0.0, step=1, precision=3,
            description="Above 0 bulges like a wide lens, below 0 pinches inward")
    if FRINGE not in cam:
        cam[FRINGE] = 0.0
        cam.id_properties_ui(FRINGE).update(
            min=0.0, max=1.0, soft_max=0.2, default=0.0, step=1, precision=3,
            description="Splits colors toward the edges of the frame")
    if FILL not in cam:
        cam[FILL] = True
        cam.id_properties_ui(FILL).update(
            default=True, description="Zoom in slightly so a bulge leaves no black corners")
    cam.update_tag()


# ---------------------------------------------------------------------------
# Compositor
# ---------------------------------------------------------------------------

def find_node(scene):
    tree = scene.compositing_node_group
    return tree.nodes.get(NODE) if tree is not None else None


def _output_socket(tree):
    outputs = [n for n in tree.nodes if n.bl_idname == "NodeGroupOutput"]
    node = next((n for n in outputs if n.is_active_output), outputs[0] if outputs else None)
    if node is None:
        node = tree.nodes.new("NodeGroupOutput")
        node.location = (500, 0)
    if not any(item.item_type == 'SOCKET' and item.in_out == 'OUTPUT'
               for item in tree.interface.items_tree):
        tree.interface.new_socket("Image", in_out='OUTPUT', socket_type='NodeSocketColor')
    return node.inputs[0]


def add_node(scene):
    """Put the lens node last in the scene's compositor, making one if needed."""
    node = find_node(scene)
    if node is not None:
        return node
    tree = scene.compositing_node_group
    if tree is None:
        tree = bpy.data.node_groups.new("Lens Distortion", "CompositorNodeTree")
        tree[TREE_TAG] = True
        scene.compositing_node_group = tree
    target = _output_socket(tree)
    if target.is_linked:
        source = target.links[0].from_socket
    else:
        layers = next((n for n in tree.nodes if n.bl_idname == "CompositorNodeRLayers"), None)
        if layers is None:
            layers = tree.nodes.new("CompositorNodeRLayers")
            layers.scene = scene
            layers.location = (target.node.location.x - 600, target.node.location.y)
        source = layers.outputs["Image"]
    node = tree.nodes.new("CompositorNodeLensdist")
    node.name = node.label = NODE
    node.location = (target.node.location.x - 200, target.node.location.y)
    tree.links.new(source, node.inputs["Image"])
    tree.links.new(node.outputs[0], target)
    return node


def _input_path(node, name):
    index = next(i for i, socket in enumerate(node.inputs) if socket.name == name)
    return f'nodes["{NODE}"].inputs[{index}].default_value'


def _cameras_with_settings():
    return [cam for cam in bpy.data.cameras if AMOUNT in cam]


def sync_drivers(scene):
    """Make the node read its values from whichever camera renders."""
    node = find_node(scene)
    tree = scene.compositing_node_group
    cameras = _cameras_with_settings()
    for prop, name, fallback in INPUTS:
        path = _input_path(node, name)
        tree.driver_remove(path)
        curve = tree.driver_add(path)
        for modifier in list(curve.modifiers):
            curve.modifiers.remove(modifier)
        driver = curve.driver
        driver.type = 'SCRIPTED'

        def variable(var_name, id_type, id_block, data_path):
            var = driver.variables.new()
            var.name = var_name
            target = var.targets[0]
            target.id_type = id_type
            target.id = id_block
            target.data_path = data_path
            target.use_fallback_value = True
            target.fallback_value = fallback

        variable("lens", 'SCENE', scene, f'camera.data["{prop}"]')
        # Not used in the expression. Blender only notices changes and
        # keyframes on data a driver points at directly.
        for i, cam in enumerate(cameras):
            variable(f"cam{i}", 'CAMERA', cam, f'["{prop}"]')
        driver.expression = "lens"  # simple enough to run without Python


@persistent
def _on_update(scene, _depsgraph=None):
    """Keep up with cameras that were duplicated or deleted."""
    node = find_node(scene)
    tree = scene.compositing_node_group
    if node is None or not tree.is_editable or tree.animation_data is None:
        return
    curve = tree.animation_data.drivers.find(_input_path(node, "Distortion"))
    if curve is None:
        return
    watched = [var.targets[0].id for var in curve.driver.variables][1:]
    if watched != _cameras_with_settings():
        sync_drivers(scene)


def remove_node(scene):
    node = find_node(scene)
    if node is None:
        return
    tree = scene.compositing_node_group
    for _prop, name, _fallback in INPUTS:
        tree.driver_remove(_input_path(node, name))
    source = node.inputs["Image"].links[0].from_socket if node.inputs["Image"].is_linked else None
    targets = [link.to_socket for link in node.outputs[0].links]
    tree.nodes.remove(node)
    if source is not None:
        for target in targets:
            tree.links.new(source, target)
    if tree.get(TREE_TAG) and {n.bl_idname for n in tree.nodes} <= {"CompositorNodeRLayers", "NodeGroupOutput"}:
        scene.compositing_node_group = None
        if tree.users == 0:
            bpy.data.node_groups.remove(tree)


# ---------------------------------------------------------------------------
# Solid and Wireframe view
# ---------------------------------------------------------------------------

_gpu = {"shader": None, "buffers": {}, "handler": None, "busy": False}

FRAGMENT = """
vec2 lens(vec2 p, float k)
{
  float t = 1.0 - 4.0 * k * dot(p, p);
  if (t < 0.0) {
    return vec2(-1.0);
  }
  return p / (1.0 + sqrt(t)) + 0.5;
}

vec4 look(vec2 uv)
{
  if (any(lessThan(uv, vec2(0.0))) || any(greaterThan(uv, vec2(1.0)))) {
    return vec4(0.0, 0.0, 0.0, 1.0);
  }
  return texture(image, (frame.xy + (uv - 0.5) * 2.0 * frame.zw) / size);
}

void main()
{
  vec2 p = scale.x * (pixel - frame.xy) / frame.zw;
  vec4 color = look(lens(p, k.y));
  if (k.x != k.z) {
    color.r = look(lens(p, k.x)).r;
    color.b = look(lens(p, k.z)).b;
  }
  // The image is ready for the screen, and Blender encodes what is drawn into
  // the viewport once more: hand it over decoded.
  vec3 c = color.rgb;
  fragColor = vec4(mix(pow((c + 0.055) / 1.055, vec3(2.4)), c / 12.92,
                       vec3(lessThanEqual(c, vec3(0.04045)))), 1.0);
}
"""


def _shader():
    if _gpu["shader"] is None:
        info = gpu.types.GPUShaderCreateInfo()
        info.push_constant('VEC4', "frame")  # center and half size, in pixels
        info.push_constant('VEC4', "k")      # red, green, blue
        info.push_constant('VEC2', "size")   # of the region
        info.push_constant('VEC2', "scale")
        info.sampler(0, 'FLOAT_2D', "image")
        info.vertex_in(0, 'VEC2', "pos")
        inter = gpu.types.GPUStageInterfaceInfo("seiji_lens_inter")
        inter.smooth('VEC2', "pixel")
        info.vertex_out(inter)
        info.fragment_out(0, 'VEC4', "fragColor")
        info.vertex_source("void main() { pixel = pos;"
                           " gl_Position = vec4(pos / size * 2.0 - 1.0, 0.0, 1.0); }")
        info.fragment_source(FRAGMENT)
        _gpu["shader"] = gpu.shader.create_from_info(info)
    return _gpu["shader"]


def _buffer(width, height):
    buffers = _gpu["buffers"]
    if (width, height) not in buffers:
        if len(buffers) >= 4:
            _free_buffers()
        buffers[width, height] = gpu.types.GPUOffScreen(width, height)
    return buffers[width, height]


def _free_buffers():
    for buffer in _gpu["buffers"].values():
        buffer.free()
    _gpu["buffers"].clear()


def node_factors(amount, fringe, fill):
    """The numbers Blender's Lens Distortion node works with: (r, g, b), scale."""
    spread = 0.25 * min(max(fringe, 0.0), 1.0)
    k = [min(max(amount + offset, -0.999), 1.0) for offset in (spread, 0.0, -spread)]
    most = max(k)
    return k, 1.0 / (1.0 + (2.0 * most if fill and most > 0.0 else most))


def _camera_frame(context, ob):
    """Center and half size of the camera frame in the viewport, in pixels."""
    matrix = ob.matrix_world.normalized()
    points = [location_3d_to_region_2d(context.region, context.region_data, matrix @ corner)
              for corner in ob.data.view_frame(scene=context.scene)]
    if None in points:
        return None
    x0, x1 = min(p.x for p in points), max(p.x for p in points)
    y0, y1 = min(p.y for p in points), max(p.y for p in points)
    if x1 - x0 < 2 or y1 - y0 < 2:
        return None
    return (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2


def _draw_viewport():
    context = bpy.context
    space = context.space_data
    if (_gpu["busy"] or space.shading.type not in {'SOLID', 'WIREFRAME'}
            or space.shading.use_compositor == 'DISABLED' or find_node(context.scene) is None):
        return
    ob = common.viewed_camera(context)
    if ob is None or ob.type != 'CAMERA' or ob.data.type not in {'PERSP', 'ORTHO'}:
        return
    amount, fringe = ob.data.get(AMOUNT, 0.0), ob.data.get(FRINGE, 0.0)
    if not amount and not fringe:
        return
    frame = _camera_frame(context, ob)
    if frame is None:
        return
    k, scale = node_factors(amount, fringe, ob.data.get(FILL, True))
    region, view = context.region, context.region_data
    buffer = _buffer(region.width, region.height)
    _gpu["busy"] = True
    try:
        buffer.draw_view3d(context.scene, context.view_layer, space, region,
                           view.view_matrix, view.window_matrix, do_color_management=True)
    finally:
        _gpu["busy"] = False

    x, y, half_x, half_y = frame
    shader = _shader()
    batch = batch_for_shader(shader, 'TRI_STRIP', {"pos": (
        (x - half_x, y - half_y), (x + half_x, y - half_y),
        (x - half_x, y + half_y), (x + half_x, y + half_y))})
    gpu.state.blend_set('NONE')
    gpu.state.depth_test_set('NONE')
    shader.uniform_float("frame", frame)
    shader.uniform_float("k", (*k, 0.0))
    shader.uniform_float("size", (region.width, region.height))
    shader.uniform_float("scale", (scale, 0.0))
    shader.uniform_sampler("image", buffer.texture_color)
    batch.draw(shader)


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

def _redraw(context):
    for window in context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


class _CameraOperator:
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    camera: StringProperty(options={'SKIP_SAVE', 'HIDDEN'})

    def camera_data(self, context):
        ob = context.scene.objects.get(self.camera)
        if ob is None or ob.type != 'CAMERA':
            return None
        if not ob.data.is_editable:
            self.report({'WARNING'}, f"{ob.name} is linked from another file")
            return None
        return ob.data


class SEIJI_OT_camera_lens_add(_CameraOperator, bpy.types.Operator):
    """Give this camera lens distortion, in renders and in this viewport. Sets up the compositor for you"""
    bl_idname = OP_ADD
    bl_label = "Add Lens Distortion"

    def execute(self, context):
        scene = context.scene
        cam = self.camera_data(context)
        if cam is None:
            return {'CANCELLED'}
        tree = scene.compositing_node_group
        if tree is not None and not tree.is_editable:
            self.report({'WARNING'}, "This scene's compositor is linked from another file")
            return {'CANCELLED'}
        new = find_node(scene) is None
        add_settings(cam)
        add_node(scene)
        sync_drivers(scene)
        if new:
            scene.render.use_compositing = True
        # Only through cameras. With a compositor of the user's own, 'ALWAYS'
        # may be there on purpose.
        space = context.space_data
        if (space is not None and space.type == 'VIEW_3D'
                and (tree is None or space.shading.use_compositor == 'DISABLED')):
            space.shading.use_compositor = 'CAMERA'
        _redraw(context)
        return {'FINISHED'}


class SEIJI_OT_camera_lens_preset(_CameraOperator, bpy.types.Operator):
    """Set the distortion of this camera"""
    bl_idname = OP_PRESET
    bl_label = "Lens Distortion Preset"

    amount: FloatProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        cam = self.camera_data(context)
        if cam is None:
            return {'CANCELLED'}
        add_settings(cam)
        cam[AMOUNT] = self.amount
        if self.amount == 0.0:
            cam[FRINGE] = 0.0
        cam.update_tag()
        _redraw(context)
        return {'FINISHED'}


class SEIJI_OT_camera_lens_show(bpy.types.Operator):
    """Show the distortion in this viewport when looking through a camera. Renders are not affected"""
    bl_idname = OP_SHOW
    bl_label = "Show in Viewport"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return context.space_data is not None and context.space_data.type == 'VIEW_3D'

    def execute(self, context):
        shading = context.space_data.shading
        shading.use_compositor = 'CAMERA' if shading.use_compositor == 'DISABLED' else 'DISABLED'
        context.area.tag_redraw()
        return {'FINISHED'}


class SEIJI_OT_camera_lens_remove(bpy.types.Operator):
    """Take lens distortion out of this scene's compositor. The cameras keep their settings"""
    bl_idname = OP_REMOVE
    bl_label = "Remove from Scene"
    bl_options = {'REGISTER', 'UNDO', 'INTERNAL'}

    def execute(self, context):
        remove_node(context.scene)
        _redraw(context)
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------

def target_camera(context):
    """The camera highlighted in the list, else the one in view, else the render camera."""
    active = context.view_layer.objects.active
    if active is not None and active.type == 'CAMERA':
        return active
    ob = common.viewed_camera(context) or context.scene.camera
    return ob if ob is not None and ob.type == 'CAMERA' else None


def draw(layout, context):
    header, body = layout.panel("seiji_camera_lens", default_closed=True)
    header.label(text="Lens Distortion")
    if body is None:
        return
    scene = context.scene
    ob = target_camera(context)
    if ob is None:
        body.label(text="Select a camera", icon='INFO')
        return
    cam = ob.data
    ready = find_node(scene) is not None

    if not cam.is_editable:
        body.label(text=f"{ob.name} is linked from another file", icon='LINKED')
    elif not ready or AMOUNT not in cam:
        body.operator(OP_ADD, text=f"Add to {ob.name}", icon='ADD').camera = ob.name
    else:
        col = body.column(align=True)
        col.label(text=ob.name, icon='OUTLINER_OB_CAMERA')
        row = col.row(align=True)
        for label, amount in PRESETS:
            op = row.operator(OP_PRESET, text=label, depress=abs(cam[AMOUNT] - amount) < 5e-4)
            op.camera, op.amount = ob.name, amount
        col.prop(cam, f'["{AMOUNT}"]', text="Distortion", slider=True)
        col.prop(cam, f'["{FRINGE}"]', text="Color Fringing", slider=True)
        col.prop(cam, f'["{FILL}"]', text="Fill Frame", toggle=True)
    if not ready:
        return

    space = context.space_data
    if space is not None and space.type == 'VIEW_3D':
        col = body.column(align=True)
        shown = space.shading.use_compositor != 'DISABLED'
        col.operator(OP_SHOW, icon='HIDE_OFF' if shown else 'HIDE_ON', depress=shown)
        viewed = common.viewed_camera(context)
        if (shown and viewed is not None and viewed != scene.camera and scene.camera is not None
                and space.shading.type in {'MATERIAL', 'RENDERED'}):
            col.label(text=f"This view uses {scene.camera.name}'s lens", icon='INFO')
    if not scene.render.use_compositing:
        body.prop(scene.render, "use_compositing", text="Use in Renders")
    body.operator(OP_REMOVE, icon='X')


# ---------------------------------------------------------------------------
# Registration, called by camera_list
# ---------------------------------------------------------------------------

classes = (
    SEIJI_OT_camera_lens_add,
    SEIJI_OT_camera_lens_preset,
    SEIJI_OT_camera_lens_show,
    SEIJI_OT_camera_lens_remove,
)
_registered = []


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
        _registered.append(cls)
    bpy.app.handlers.depsgraph_update_post.append(_on_update)
    if not bpy.app.background:
        _gpu["handler"] = bpy.types.SpaceView3D.draw_handler_add(
            _draw_viewport, (), 'WINDOW', 'POST_PIXEL')


def unregister():
    if _gpu["handler"] is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_gpu["handler"], 'WINDOW')
        _gpu["handler"] = None
    _free_buffers()
    _gpu["shader"] = None
    if _on_update in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(_on_update)
    for cls in reversed(_registered):
        bpy.utils.unregister_class(cls)
    _registered.clear()
