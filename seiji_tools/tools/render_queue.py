# SPDX-License-Identifier: GPL-3.0-or-later
"""Render Queue, the queue buttons of the Render panel (render_panel.py)

Queue Image / Queue Animation save a snapshot of the file as it is now and hand
it to the Render Queue, a separate small program (queue_app/) that renders its
list in background Blenders. It keeps going when this Blender is closed.
Queue Shots does so for every camera that is starred in the Cameras panel.

The program is copied out of the add-on before it is started, so updating the
add-on never pulls files away from a running queue.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
import webbrowser

import bpy
from bpy.props import BoolProperty


OP_ADD = "seiji.queue_add"
OP_OPEN = "seiji.queue_open"
OP_SHOTS = "seiji.queue_shots"

SOURCE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "queue_app")
WINDOWS = sys.platform == "win32"


def queue_folder():
    """Outside the add-on and Blender's own folders, so every version shares one queue."""
    override = os.environ.get("SEIJI_QUEUE_DIR")
    if override:
        return override
    if WINDOWS:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
    elif sys.platform == "darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "Seiji Render Queue")


# ---------------------------------------------------------------------------
# The program
# ---------------------------------------------------------------------------

_web = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy


def _version():
    import tomllib
    try:
        with open(os.path.join(os.path.dirname(SOURCE), "blender_manifest.toml"), "rb") as file:
            return tomllib.load(file)["version"]
    except (OSError, KeyError, ValueError):
        return "0"


def _call(info, path, data=None):
    request = urllib.request.Request(
        f"http://127.0.0.1:{info['port']}{path}",
        data=None if data is None else json.dumps(data).encode(),
        headers={"X-Queue-Token": info["token"], "Content-Type": "application/json"})
    with _web.open(request, timeout=1.0) as reply:
        return json.loads(reply.read())


def running_server():
    """Where the running program listens, or None."""
    try:
        with open(os.path.join(queue_folder(), "server.json"), encoding="utf-8") as file:
            info = json.load(file)
        return info if _call(info, "/ping").get("app") == "seiji-render-queue" else None
    except (OSError, ValueError, KeyError):
        return None


def _python():
    name = "python.exe" if WINDOWS else f"python{sys.version_info.major}.{sys.version_info.minor}"
    path = os.path.join(sys.prefix, "bin", name)
    return path if os.path.isfile(path) else sys.executable


def _launch(root, version):
    app = os.path.join(root, "app", version)
    os.makedirs(app, exist_ok=True)
    for name in ("server.py", "worker.py", "page.html"):
        shutil.copyfile(os.path.join(SOURCE, name), os.path.join(app, name))
    command = [_python(), "-I", os.path.join(app, "server.py"), "--dir", root, "--version", version]
    with open(os.path.join(root, "server.log"), "w", encoding="utf-8") as log:
        options = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": log, "cwd": root}
        if WINDOWS:
            quiet = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            try:  # leave the group this Blender may be in, to outlive it
                subprocess.Popen(command, creationflags=quiet | subprocess.CREATE_BREAKAWAY_FROM_JOB, **options)
            except OSError:
                subprocess.Popen(command, creationflags=quiet, **options)
        else:
            subprocess.Popen(command, start_new_session=True, **options)


def ensure_server():
    """Start the program if needed. Returns (where it listens or None, just started)."""
    root = queue_folder()
    version = _version()
    info = running_server()
    if info is not None and info.get("version") != version:
        try:  # an older copy makes way, unless it is busy
            state = _call(info, "/state")
            if not state["running"] and not any(j["status"] in ("rendering", "reading") for j in state["jobs"]):
                _call(info, "/api/quit", {})
                for _ in range(40):
                    time.sleep(0.1)
                    if running_server() is None:
                        break
                info = running_server()
        except (OSError, ValueError, KeyError):
            info = running_server()
    if info is not None:
        return info, False
    _launch(root, version)
    for _ in range(80):
        time.sleep(0.1)
        info = running_server()
        if info is not None:
            return info, True
    return None, False


def _default_browser():
    """Path of the default browser if it can show a page as a plain window."""
    if not WINDOWS:
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\http\UserChoice") as key:
            choice = winreg.QueryValueEx(key, "ProgId")[0]
    except OSError:
        return None
    name = "chrome.exe" if choice.startswith("Chrome") else "msedge.exe" if choice.startswith("MSEdge") else None
    if name is None:
        return None
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            path = winreg.QueryValue(hive, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{name}")
        except OSError:
            continue
        if path and os.path.isfile(path.strip('"')):
            return path.strip('"')
    return None


def _raise_open_page():
    """Bring a queue window that is already open to the front. False if there is none."""
    if not WINDOWS:
        return False
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    user32.SetForegroundWindow.argtypes = user32.IsIconic.argtypes = user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(window, _):
        text = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(window, text, 256)
        # "Render Queue" or "42% Render Queue", with the browser's name behind it in a normal tab
        if user32.IsWindowVisible(window) and re.match(r"(\d+% )?Render Queue($| - )", text.value):
            found.append(window)
        return True

    user32.EnumWindows(look, 0)
    if not found:
        return False
    if user32.IsIconic(found[0]):
        user32.ShowWindow(found[0], 9)  # restore
    user32.SetForegroundWindow(found[0])
    return True


def open_page(info):
    if _raise_open_page():
        return
    url = f"http://127.0.0.1:{info['port']}/"
    browser = _default_browser()
    if browser:
        try:
            subprocess.Popen([browser, f"--app={url}", "--window-size=980,760"])
            return
        except OSError:
            pass
    webbrowser.open(url)


# ---------------------------------------------------------------------------
# Handing over jobs
# ---------------------------------------------------------------------------

def _devices():
    addon = bpy.context.preferences.addons.get("cycles")
    if addon is None:
        return None
    try:
        kind = addon.preferences.compute_device_type
        devices = addon.preferences.devices
        return {"type": kind, "on": [d.id for d in devices if d.use],
                "off": [d.id for d in devices if not d.use]} if len(devices) else None
    except AttributeError:
        return None


def _common(context):
    from . import render_panel
    return {"binary": bpy.app.binary_path, "devices": _devices(),
            "presets": {p[0]: render_panel.preset_values(context, p[0]) for p in render_panel.PRESETS}}


def _send(root, data):
    inbox = os.path.join(root, "inbox")
    os.makedirs(inbox, exist_ok=True)
    name = f"{time.time():.3f}_{uuid.uuid4().hex[:6]}"
    temp = os.path.join(inbox, name + ".tmp")
    with open(temp, "w", encoding="utf-8") as file:
        json.dump(data, file)
    os.replace(temp, os.path.join(inbox, name + ".json"))


def make_job(context, animation, frames=None):
    """Snapshot of the scene as it is now, and what to render of it."""
    from . import camera_range, render_panel
    scene = context.scene
    render = scene.render
    values = render_panel.current_values(scene)
    job_id = uuid.uuid4().hex[:12]
    folder = os.path.join(queue_folder(), "jobs", job_id)
    os.makedirs(folder)
    snapshot = os.path.join(folder, "scene.blend")
    try:
        bpy.ops.wm.save_as_mainfile(filepath=snapshot, copy=True, relative_remap=True)
    except RuntimeError:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    frame = scene.frame_current
    first, last = frames or camera_range.render_range(scene)
    return {
        "id": job_id, "blend": snapshot, "source": bpy.data.filepath, "mode": "anim" if animation else "still",
        "name": os.path.splitext(os.path.basename(bpy.data.filepath))[0],
        "scene": scene.name, "camera": scene.camera.name,
        "start": first if animation else frame, "end": last if animation else frame,
        "step": scene.frame_step, "size": [render.resolution_x, render.resolution_y],
        "percent": render.resolution_percentage, "engine": render.engine,
        "samples": values.get("samples", values.get("eevee", 0)),
        "noise": round(values.get("noise", 0.0), 5),
        "denoiser": scene.cycles.denoiser if render.engine == 'CYCLES' and scene.cycles.use_denoising else "",
        "movie": render.is_movie_format,
        "auto": scene.seiji_render_auto, "folder": os.path.abspath(render_panel.output_folder(scene)),
        "base": render_panel.base_name(scene), "filepath": bpy.path.abspath(render.filepath),
        "binary": bpy.app.binary_path, "devices": _devices(),
        # Drivers and scripts run in the queue if they run here.
        "trusted": bool(context.preferences.filepaths.use_scripts_auto_execute or not bpy.app.autoexec_fail),
    }


def make_shot_jobs(context):
    """One job per starred camera, with its own range or else the timeline's."""
    from . import camera_range
    scene = context.scene
    jobs = []
    try:
        for ob in camera_range.shots(scene):
            with camera_range.borrowed_camera(scene, ob):
                job = make_job(context, True, camera_range.stored(ob) or camera_range.timeline(scene))
            if not job["auto"]:  # a fixed output path would be the same for all of them
                folder, name = os.path.split(job["filepath"])
                job["filepath"] = os.path.join(folder, f"{bpy.path.clean_name(ob.name)}_{name}")
            jobs.append(job)
    except (OSError, RuntimeError):
        for job in jobs:
            shutil.rmtree(os.path.dirname(job["blend"]), ignore_errors=True)
        raise
    return jobs


_count = {"stamp": None, "text": ""}


def waiting_text():
    """What the list holds, for the button. Reads the file only when it changed."""
    path = os.path.join(queue_folder(), "queue.json")
    try:
        stamp = os.stat(path).st_mtime_ns
        if stamp != _count["stamp"]:
            with open(path, encoding="utf-8") as file:
                statuses = [j["status"] for j in json.load(file)["jobs"]]
            waiting = sum(s in ("waiting", "reading") for s in statuses)
            _count["stamp"] = stamp
            _count["text"] = f" ({waiting} waiting)" if waiting else ""
    except (OSError, ValueError, KeyError):
        _count["text"] = ""
    return _count["text"]


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

class SEIJI_OT_queue_add(bpy.types.Operator):
    """Add this shot to the render queue"""
    bl_idname = OP_ADD
    bl_label = "Add to Render Queue"

    animation: BoolProperty(default=False, options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, properties):
        what = "the frame range" if properties.animation else "the current frame"
        return (f"Add {what} to the render queue as the file is now. "
                "You can keep working; later changes do not affect it")

    @classmethod
    def poll(cls, context):
        if context.scene.camera is None:
            cls.poll_message_set("The scene has no camera")
            return False
        if not bpy.data.filepath:
            cls.poll_message_set("Save the .blend first")
            return False
        return True

    def execute(self, context):
        scene = context.scene
        if not self.animation and scene.render.is_movie_format:
            self.report({'ERROR'}, "Output is set to video. Pick an image format to save a still")
            return {'CANCELLED'}
        context.window.cursor_set('WAIT')
        try:
            job = make_job(context, self.animation)
            _send(queue_folder(), {**_common(context), "job": job})
            info, started = ensure_server()
        except (OSError, RuntimeError) as ex:
            self.report({'ERROR'}, f"Could not add to the queue: {str(ex).strip()}")
            return {'CANCELLED'}
        finally:
            context.window.cursor_set('DEFAULT')
        if info is None:
            self.report({'WARNING'}, "Added, but the render queue did not start. Try Open Queue")
            return {'FINISHED'}
        if started:
            open_page(info)
        self.report({'INFO'}, f"Queued {job['base']}")
        return {'FINISHED'}


class SEIJI_OT_queue_shots(bpy.types.Operator):
    """Queue the animation of every starred camera"""
    bl_idname = OP_SHOTS
    bl_label = "Queue Shots"

    @classmethod
    def description(cls, context, _properties):
        from . import camera_range
        scene = context.scene
        lines = []
        for ob in camera_range.shots(scene):
            frames = camera_range.stored(ob)
            lines.append(f"{ob.name}: {camera_range.text(frames or camera_range.timeline(scene))}"
                         + ("" if frames else " (timeline, no range stored)"))
        return "Queue the animation of every starred camera, as the file is now:\n" + "\n".join(lines)

    @classmethod
    def poll(cls, context):
        if not bpy.data.filepath:
            cls.poll_message_set("Save the .blend first")
            return False
        return True

    def execute(self, context):
        context.window.cursor_set('WAIT')
        try:
            jobs = make_shot_jobs(context)
            if not jobs:
                self.report({'WARNING'}, "No camera is starred as a shot")
                return {'CANCELLED'}
            shared = _common(context)
            for job in jobs:
                _send(queue_folder(), {**shared, "job": job})
            info, started = ensure_server()
        except (OSError, RuntimeError) as ex:
            self.report({'ERROR'}, f"Could not add to the queue: {str(ex).strip()}")
            return {'CANCELLED'}
        finally:
            context.window.cursor_set('DEFAULT')
        if info is None:
            self.report({'WARNING'}, "Added, but the render queue did not start. Try Open Queue")
            return {'FINISHED'}
        if started:
            open_page(info)
        self.report({'INFO'}, f"Queued {len(jobs)} shot{'' if len(jobs) == 1 else 's'}: "
                              + ", ".join(job["camera"] for job in jobs))
        return {'FINISHED'}


class SEIJI_OT_queue_open(bpy.types.Operator):
    """Open the render queue: start, pause and reorder jobs, or add other .blend files"""
    bl_idname = OP_OPEN
    bl_label = "Open Render Queue"

    def execute(self, context):
        try:
            _send(queue_folder(), _common(context))
            info, _started = ensure_server()
        except OSError as ex:
            self.report({'ERROR'}, f"Could not open the queue: {ex}")
            return {'CANCELLED'}
        if info is None:
            self.report({'ERROR'}, "The render queue did not start")
            return {'CANCELLED'}
        open_page(info)
        return {'FINISHED'}


def draw_shots(layout, scene):
    """Only when there are starred cameras."""
    from . import camera_range
    if hasattr(bpy.types.Object, "seiji_shot"):
        count = len(camera_range.shots(scene))
        if count:
            layout.operator(OP_SHOTS, text=f"Queue Shots ({count})", icon='SOLO_ON')


def draw(layout, scene):
    row = layout.row(align=True)
    row.operator(OP_ADD, text="Queue Image", icon='ADD').animation = False
    row.operator(OP_ADD, text="Queue Animation", icon='ADD').animation = True
    draw_shots(layout, scene)
    layout.operator(OP_OPEN, text="Open Queue" + waiting_text(), icon='PRESET')


# ---------------------------------------------------------------------------
# Registration, called by render_panel
# ---------------------------------------------------------------------------

classes = (SEIJI_OT_queue_add, SEIJI_OT_queue_shots, SEIJI_OT_queue_open)
_registered = []


def register():
    for cls in classes:
        bpy.utils.register_class(cls)
        _registered.append(cls)


def unregister():
    for cls in reversed(_registered):
        bpy.utils.unregister_class(cls)
    _registered.clear()
