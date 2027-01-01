# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs inside a background Blender for one queue job, started by server.py

    blender -b <file> --python worker.py -- <request.json>

Reports to the queue as lines starting with "@SRQ ", followed by JSON.
"""

import json
import os
import sys
import time
import traceback

import bpy


def say(**message):
    sys.stdout.write("\n@SRQ " + json.dumps(message) + "\n")
    sys.stdout.flush()


class Hopeless(Exception):
    """An error that trying again will not fix."""


# ---------------------------------------------------------------------------
# Reading a file that was added from the queue window
# ---------------------------------------------------------------------------

def cycles_quality(scene):
    if scene.render.engine != 'CYCLES':
        return {"noise": 0.0, "denoiser": ""}
    cycles = scene.cycles
    return {"noise": round(cycles.adaptive_threshold, 5) if cycles.use_adaptive_sampling else 0.0,
            "denoiser": cycles.denoiser if cycles.use_denoising else ""}


def describe(scene):
    """Everything the queue needs to know about a scene."""
    render = scene.render
    engine = render.engine
    if engine == 'CYCLES':
        samples = scene.cycles.samples
    elif engine == 'BLENDER_WORKBENCH':
        samples = 0
    else:
        samples = scene.eevee.taa_render_samples
    folder = getattr(scene, "seiji_render_folder", "") or "//renders"
    blend = os.path.splitext(os.path.basename(bpy.data.filepath))[0]
    camera = scene.camera.name if scene.camera else ""
    return {
        "name": blend, "source": bpy.data.filepath, "scene": scene.name, "camera": camera,
        "start": scene.frame_start, "end": scene.frame_end, "step": scene.frame_step,
        "size": [render.resolution_x, render.resolution_y], "percent": render.resolution_percentage,
        "engine": engine, "samples": samples, **cycles_quality(scene), "movie": render.is_movie_format,
        "auto": getattr(scene, "seiji_render_auto", True),
        "folder": os.path.abspath(bpy.path.abspath(folder)),
        "base": bpy.path.clean_name(f"{blend}_{camera or 'NoCamera'}"),
        "filepath": bpy.path.abspath(render.filepath),
    }


def read(request):
    keep = request.get("keep")
    if keep:  # a newer version of a shot in the list: same scene, same camera
        scene = bpy.data.scenes.get(keep["scene"])
        if scene is None:
            raise Hopeless(f"The scene {keep['scene']} is not in the file any more")
        camera = scene.objects.get(keep["camera"])
        if camera is None or camera.type != 'CAMERA':
            raise Hopeless(f"{keep['camera']} is not in the file any more")
        scene.camera = camera
    else:
        scene = bpy.context.scene
    if scene.camera is None:
        raise Hopeless("This file has no camera")
    info = describe(scene)
    bpy.ops.wm.save_as_mainfile(filepath=request["snapshot"], copy=True, relative_remap=True)
    say(info=info)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def use_devices(wanted):
    """Render on the devices that were on when the job was queued."""
    addon = bpy.context.preferences.addons.get("cycles")
    if not wanted or addon is None:
        return
    prefs = addon.preferences
    try:
        prefs.compute_device_type = wanted["type"]
        prefs.get_devices()
        for device in prefs.devices:
            if device.id in wanted["on"] or device.id in wanted["off"]:
                device.use = device.id in wanted["on"]
    except (TypeError, AttributeError, KeyError):
        pass  # other hardware or Blender version: keep the saved preferences


def apply_quality(scene, values):
    scene.render.resolution_percentage = values["size"]
    if scene.render.engine == 'CYCLES':
        scene.cycles.samples = values["samples"]
        scene.cycles.use_adaptive_sampling = values["noise"] > 0.0
        if values["noise"] > 0.0:
            scene.cycles.adaptive_threshold = values["noise"]
    elif scene.render.engine != 'BLENDER_WORKBENCH':
        scene.eevee.taa_render_samples = values["eevee"]


def apply_custom(scene, values):
    """Settings made for this job in the queue."""
    render = scene.render
    render.resolution_x, render.resolution_y = values["width"], values["height"]
    render.resolution_percentage = values["percent"]
    if render.engine == 'CYCLES':
        cycles = scene.cycles
        cycles.samples = values["samples"]
        if values["noise"] is not None:
            cycles.use_adaptive_sampling = values["noise"] > 0.0
            if values["noise"] > 0.0:
                cycles.adaptive_threshold = values["noise"]
        if values["denoiser"] is not None:
            cycles.use_denoising = bool(values["denoiser"])
        if values["denoiser"]:
            try:
                cycles.denoiser = values["denoiser"]
            except TypeError:
                say(warning=f"This computer has no {values['denoiser'].title()} denoiser, used {cycles.denoiser.title()}")
    elif render.engine != 'BLENDER_WORKBENCH':
        scene.eevee.taa_render_samples = values["samples"]


def missing_files():
    names = []
    for library in bpy.data.libraries:
        if not os.path.exists(bpy.path.abspath(library.filepath)):
            names.append(os.path.basename(library.filepath))
    for image in bpy.data.images:
        if (image.source == 'FILE' and image.filepath and image.packed_file is None and image.users
                and not os.path.exists(bpy.path.abspath(image.filepath, library=image.library))):
            names.append(os.path.basename(image.filepath))
    return sorted(set(names))


def runs(frames, step):
    """[1, 2, 3, 7, 8] -> [(1, 3), (7, 8)]"""
    out = []
    for frame in frames:
        if out and frame == out[-1][1] + step:
            out[-1][1] = frame
        else:
            out.append([frame, frame])
    return out


class Thumbnails:
    """Small JPEG of the latest frame, made from the saved file.

    Uses OpenImageIO, not bpy.data.images: adding and removing data-blocks
    between two frames of an animation crashes Blender.
    """

    WIDTH = 640

    def __init__(self, scene, path):
        self.path = path
        view = scene.view_settings
        self.display = scene.display_settings.display_device
        self.view = view.view_transform
        self.look = "" if view.look == 'None' else view.look
        self.gain = 2.0 ** view.exposure
        self.config = os.environ.get("OCIO") or os.path.join(
            bpy.utils.resource_path('LOCAL'), "datafiles", "colormanagement", "config.ocio")

    def make(self, source):
        try:
            import OpenImageIO as oiio
            algo = oiio.ImageBufAlgo
            image = oiio.ImageBuf(source)
            spec = image.spec()
            names = list(spec.channelnames)
            if len(names) < 3:
                picked = (0, 0, 0)
            else:  # the combined pass of a multilayer file, or plain RGB
                picked = tuple(next((i for i, n in enumerate(names) if n == c or n.endswith("Combined." + c)), k)
                               for k, c in enumerate("RGB"))
            image = algo.channels(image, picked, ("R", "G", "B"))
            width = min(self.WIDTH, spec.width)
            height = max(1, round(spec.height * width / spec.width))
            image = algo.resample(image, roi=oiio.ROI(0, width, 0, height, 0, 1, 0, 3))
            if source.lower().endswith((".exr", ".hdr")):  # no look in these yet
                if self.gain != 1.0:
                    image = algo.mul(image, self.gain)
                shown = algo.ociodisplay(image, self.display, self.view, "scene_linear",
                                         looks=self.look, colorconfig=self.config)
                image = algo.pow(image, 1 / 2.2) if shown.has_error else shown
            temp = self.path + ".new.jpg"
            if image.has_error or not image.write(temp):
                raise RuntimeError(image.geterror())
            os.replace(temp, self.path)
            return True
        except Exception as ex:  # never worth stopping a render for
            print("No thumbnail:", ex)
            return False

    def make_from_video(self, source):
        """Only for when rendering is over."""
        try:
            scene = bpy.data.scenes.new("seiji_queue_thumb")
            scene.render.image_settings.file_format = 'JPEG'
            scene.view_settings.view_transform = 'Standard'
            bpy.data.images.load(source).save_render(self.path, scene=scene)
            return True
        except (RuntimeError, TypeError) as ex:
            print("No thumbnail:", ex)
            return False


def fix_relative_outputs(source):
    """Blender leaves these paths alone when it saves the snapshot elsewhere."""
    folder = os.path.dirname(source)
    trees = [s.compositing_node_group for s in bpy.data.scenes if s.compositing_node_group]
    trees += [t for t in bpy.data.node_groups if t.bl_idname == "CompositorNodeTree"]
    for tree in set(trees):
        for node in tree.nodes:
            if node.bl_idname == "CompositorNodeOutputFile" and tree.is_editable:
                name = "directory" if hasattr(node, "directory") else "base_path"
                path = getattr(node, name)
                if path.startswith("//"):
                    setattr(node, name, os.path.normpath(os.path.join(folder, path[2:])))


def render(request):
    scene = bpy.data.scenes.get(request["scene"])
    if scene is None:
        raise Hopeless(f"The scene {request['scene']} is not in the file")
    if scene.camera is None:
        raise Hopeless("The scene has no camera")

    fix_relative_outputs(request["source"])
    use_devices(request.get("devices"))
    if request.get("quality_values"):
        apply_quality(scene, request["quality_values"])
    if request.get("custom"):
        apply_custom(scene, request["custom"])
    missing = missing_files()
    if missing:
        say(warning=("Missing: " + ", ".join(missing[:3])
                     + (f" and {len(missing) - 3} more" if len(missing) > 3 else "")))
    elif bpy.app.autoexec_fail:
        say(warning="Python drivers and scripts in this file were blocked. Queue it from Blender to allow them")

    still = request["mode"] == "still"
    movie = scene.render.is_movie_format and not still
    step = max(1, request["step"])
    scene.render.filepath = request["output"]
    scene.frame_step = step
    thumbnails = Thumbnails(scene, request["thumb"])
    clock = {"frame": time.monotonic(), "said": 0.0}
    written = set()

    def frame_file(frame):
        return bpy.path.abspath(scene.render.frame_path(frame=frame))

    def on_start(sc, *_):
        clock["frame"] = time.monotonic()
        say(frame=sc.frame_current)

    def on_stats(*args):
        now = time.monotonic()
        if now - clock["said"] > 0.4:
            clock["said"] = now
            say(stats=next((a for a in args if isinstance(a, str)), ""))

    def on_write(sc, *_):
        frame = sc.frame_current
        written.add(frame)
        seconds = time.monotonic() - clock["frame"]
        clock["frame"] = time.monotonic()
        path = "" if movie else still_file if still else frame_file(frame)
        say(done=frame, seconds=seconds, file=path, thumb=bool(path) and thumbnails.make(path))

    handlers = bpy.app.handlers
    handlers.render_pre.append(on_start)
    handlers.render_stats.append(on_stats)
    handlers.render_write.append(on_write)

    if still:
        still_file = request["output"]
        if scene.render.use_file_extension and not still_file.lower().endswith(scene.render.file_extension):
            still_file += scene.render.file_extension
        scene.frame_set(request["start"])
        bpy.ops.render.render(write_still=True, scene=scene.name)
        if not os.path.exists(still_file):
            raise RuntimeError("Blender finished without saving the image")
        return

    frames = list(range(request["start"], request["end"] + 1, step))
    if movie:
        todo = frames
    else:
        done = set(request["done"])
        todo = [f for f in frames if f not in done or not os.path.exists(frame_file(f))]
        say(todo=todo and len(todo))
    for first, last in runs(todo, step):
        scene.frame_start, scene.frame_end = first, last
        bpy.ops.render.render(animation=True, scene=scene.name)
    lost = [f for f in todo if f not in written and (movie or not os.path.exists(frame_file(f)))]
    if lost:
        raise RuntimeError(f"{len(lost)} of {len(frames)} frames were not saved")
    if movie:
        folder = os.path.dirname(bpy.path.abspath(scene.render.filepath))
        files = [entry for entry in os.scandir(folder) if entry.is_file()]
        if not files:
            raise RuntimeError("Blender finished without saving the video")
        newest = max(files, key=lambda entry: entry.stat().st_mtime).path
        say(file=newest, thumb=thumbnails.make_from_video(newest))


# ---------------------------------------------------------------------------
# MP4 preview
# ---------------------------------------------------------------------------

def make_mp4(request):
    """Turn the finished frames into an MP4 beside their folder, looking like the frames do."""
    source = bpy.data.scenes.get(request["scene"])
    if source is None:
        raise Hopeless(f"The scene {request['scene']} is not in the file")
    step = max(1, request["step"])
    source.render.filepath = request["output"]
    files = [bpy.path.abspath(source.render.frame_path(frame=f)) for f in range(request["start"], request["end"] + 1, step)]
    files = [f for f in files if os.path.exists(f)]
    if not files:
        raise Hopeless("The frames are not there any more")
    linear = source.render.image_settings.file_format in {'OPEN_EXR', 'OPEN_EXR_MULTILAYER', 'HDR'}

    scene = bpy.data.scenes.new("seiji_queue_mp4")
    render = scene.render
    strips = scene.sequence_editor_create().strips
    strip = strips.new_image("frames", files[0], 1, 1, fit_method='STRETCH')
    width, height = strip.elements[0].orig_width, strip.elements[0].orig_height
    for path in files[1:]:
        strip.elements.append(os.path.basename(path))
    strip.frame_final_duration = len(files)
    # H.264 needs even sides.
    render.resolution_x, render.resolution_y = max(2, width // 2 * 2), max(2, height // 2 * 2)
    render.resolution_percentage = 100
    strip.transform.scale_x, strip.transform.scale_y = render.resolution_x / width, render.resolution_y / height
    scene.frame_start, scene.frame_end = 1, len(files)
    render.fps, render.fps_base = source.render.fps, source.render.fps_base * step  # real speed with skipped frames
    render.use_sequencer, render.use_compositing = True, False
    scene.display_settings.display_device = source.display_settings.display_device
    view = scene.view_settings
    if linear:  # these frames have no look yet
        for name in ("view_transform", "look", "exposure", "gamma"):
            try:
                setattr(view, name, getattr(source.view_settings, name))
            except TypeError:
                pass
    else:
        view.view_transform = 'Standard'
    render.image_settings.media_type = 'VIDEO'
    render.image_settings.file_format = 'FFMPEG'
    ffmpeg = render.ffmpeg
    ffmpeg.format, ffmpeg.codec = 'MPEG4', 'H264'
    ffmpeg.constant_rate_factor, ffmpeg.ffmpeg_preset = 'HIGH', 'GOOD'
    ffmpeg.audio_codec = 'NONE'

    folder = os.path.dirname(files[0])
    final = folder + ".mp4" if request["own_folder"] else os.path.join(
        folder, (os.path.basename(request["output"]).replace("#", "").strip("_-. ") or "preview") + ".mp4")
    part = final[:-4] + ".part.mp4"
    render.filepath = part

    def on_write(sc, *_):
        say(part=sc.frame_current / len(files))

    bpy.app.handlers.render_write.append(on_write)
    bpy.ops.render.render(animation=True, scene=scene.name)
    if not os.path.exists(part) or os.path.getsize(part) < 100:
        raise RuntimeError("Blender finished without saving the MP4")
    os.replace(part, final)
    say(mp4=final)


def main():
    with open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8") as file:
        request = json.load(file)
    try:
        {"read": read, "render": render, "mp4": make_mp4}[request["task"]](request)
    except Hopeless as ex:
        say(error=str(ex), hopeless=True)
        code = 3
    except Exception as ex:
        traceback.print_exc()
        say(error=str(ex).strip().splitlines()[-1] if str(ex).strip() else type(ex).__name__)
        code = 4
    else:
        say(finished=True)
        code = 0
    sys.stdout.flush()
    os._exit(code)  # nothing to save, and add-ons cannot hold up the exit


main()
