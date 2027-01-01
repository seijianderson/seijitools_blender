# SPDX-License-Identifier: GPL-3.0-or-later
"""Seiji Render Queue

A small local program that renders queued .blend files one after another. It is
started by the Render panel in Blender, runs on the Python that comes with
Blender, and is used through a page at 127.0.0.1. It keeps going when Blender
is closed, and quits by itself when it has nothing to do.

Everything lives in one folder:
    queue.json          the list
    server.json         where the running program listens
    inbox/<id>.json     jobs from Blender, waiting to be picked up
    jobs/<id>/          snapshot of the file, thumbnail and log
"""

import argparse
import ctypes
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
WINDOWS = os.name == "nt"
PORT = 47815
IDLE_QUIT = 600        # seconds without anything to do and without a page open
MAX_ATTEMPTS = 3       # in a row without finishing a single frame
STATUSES = ("reading", "waiting", "rendering", "done", "failed", "cancelled")


# ---------------------------------------------------------------------------
# Operating system
# ---------------------------------------------------------------------------

if WINDOWS:
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.SetThreadExecutionState.argtypes = (wintypes.DWORD,)
    ntdll.NtSuspendProcess.argtypes = (wintypes.HANDLE,)
    ntdll.NtResumeProcess.argtypes = (wintypes.HANDLE,)

    class _Limits(ctypes.Structure):
        # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wintypes.DWORD),
                    ("sizes", ctypes.c_size_t * 2), ("active", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD),
                    ("scheduling", wintypes.DWORD), ("io", ctypes.c_uint64 * 6),
                    ("memory", ctypes.c_size_t * 4)]

    def _make_leash():
        """Renders end together with this program, whatever ends it."""
        leash = kernel32.CreateJobObjectW(None, None)
        limits = _Limits()
        limits.flags = 0x2000  # KILL_ON_JOB_CLOSE
        kernel32.SetInformationJobObject(leash, 9, ctypes.byref(limits), ctypes.sizeof(limits))
        return leash

    _leash = _make_leash()


def start_process(command):
    options = {}
    if WINDOWS:
        options["creationflags"] = (subprocess.CREATE_NO_WINDOW
                                    | subprocess.BELOW_NORMAL_PRIORITY_CLASS)
    process = subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        encoding="utf-8", errors="replace", bufsize=1, **options)
    if WINDOWS:
        kernel32.AssignProcessToJobObject(_leash, int(process._handle))
    return process


def freeze(process, frozen):
    if WINDOWS:
        (ntdll.NtSuspendProcess if frozen else ntdll.NtResumeProcess)(int(process._handle))
    else:
        process.send_signal(signal.SIGSTOP if frozen else signal.SIGCONT)


def keep_awake(on):
    """Stop the computer from going to sleep. Has to come from a lasting thread."""
    if WINDOWS:
        kernel32.SetThreadExecutionState(0x80000000 | (0x1 if on else 0))


def show_in_folder(path):
    folder = path if os.path.isdir(path) else os.path.dirname(path)
    if WINDOWS:
        if os.path.isfile(path):
            subprocess.Popen(f'explorer /select,"{os.path.normpath(path)}"')
        else:
            os.startfile(folder)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", folder])


def open_file(path):
    """In whatever plays it on this computer."""
    if WINDOWS:
        os.startfile(path)
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


def ask_for_files():
    """The system's file picker. None when there is none to show."""
    if not WINDOWS:
        return None
    from ctypes import wintypes

    class OpenFileName(ctypes.Structure):
        _fields_ = [
            ("lStructSize", wintypes.DWORD), ("hwndOwner", wintypes.HWND),
            ("hInstance", wintypes.HINSTANCE), ("lpstrFilter", wintypes.LPCWSTR),
            ("lpstrCustomFilter", wintypes.LPWSTR), ("nMaxCustFilter", wintypes.DWORD),
            ("nFilterIndex", wintypes.DWORD), ("lpstrFile", ctypes.c_void_p),
            ("nMaxFile", wintypes.DWORD), ("lpstrFileTitle", wintypes.LPWSTR),
            ("nMaxFileTitle", wintypes.DWORD), ("lpstrInitialDir", wintypes.LPCWSTR),
            ("lpstrTitle", wintypes.LPCWSTR), ("Flags", wintypes.DWORD),
            ("nFileOffset", wintypes.WORD), ("nFileExtension", wintypes.WORD),
            ("lpstrDefExt", wintypes.LPCWSTR), ("lCustData", wintypes.LPARAM),
            ("lpfnHook", ctypes.c_void_p), ("lpTemplateName", wintypes.LPCWSTR),
            ("pvReserved", ctypes.c_void_p), ("dwReserved", wintypes.DWORD),
            ("FlagsEx", wintypes.DWORD)]

    user32 = ctypes.WinDLL("user32")
    user32.GetForegroundWindow.restype = wintypes.HWND
    comdlg32 = ctypes.WinDLL("comdlg32")
    ctypes.WinDLL("ole32").CoInitializeEx(None, 2)
    buffer = ctypes.create_unicode_buffer(65536)
    ask = OpenFileName()
    ask.lStructSize = ctypes.sizeof(ask)
    ask.hwndOwner = user32.GetForegroundWindow()
    ask.lpstrFilter = "Blender files\0*.blend\0\0"
    ask.lpstrFile = ctypes.cast(buffer, ctypes.c_void_p)
    ask.nMaxFile = len(buffer)
    ask.lpstrTitle = "Add to Render Queue"
    # EXPLORER | FILEMUSTEXIST | PATHMUSTEXIST | ALLOWMULTISELECT | NOCHANGEDIR | HIDEREADONLY
    ask.Flags = 0x80000 | 0x1000 | 0x800 | 0x200 | 0x8 | 0x4
    if not comdlg32.GetOpenFileNameW(ctypes.byref(ask)):
        return []
    parts = [p for p in buffer[:].split("\0\0", 1)[0].split("\0") if p]
    if len(parts) == 1:
        return parts
    return [os.path.join(parts[0], name) for name in parts[1:]]


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def write_json(path, data):
    temp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(temp, "w", encoding="utf-8") as file:
        json.dump(data, file)
    for attempt in range(20):
        try:
            os.replace(temp, path)
            return
        except PermissionError:  # being read this moment
            time.sleep(0.05)
    os.remove(temp)


def link_cache(source, folder):
    """Baked simulations are looked up by the name of the .blend. Let the snapshot find them."""
    link = os.path.join(folder, "blendcache_scene")
    cache = os.path.join(os.path.dirname(source),
                         "blendcache_" + os.path.splitext(os.path.basename(source))[0])
    if os.path.lexists(link) or not os.path.isdir(cache):
        return
    try:
        if WINDOWS:
            import _winapi
            _winapi.CreateJunction(cache, link)
        else:
            os.symlink(cache, link)
    except OSError as ex:
        print("Could not link", cache, ex)


def delete_job_folder(folder):
    """Remove the link to the cache first, never what it points to."""
    link = os.path.join(folder, "blendcache_scene")
    try:
        if os.path.lexists(link):
            (os.rmdir if WINDOWS else os.unlink)(link)
        shutil.rmtree(folder, ignore_errors=True)
    except OSError as ex:
        print("Could not delete", folder, ex)


def next_output(job):
    """Numbered path that does not exist yet, named like the Render panel does."""
    if not job["auto"]:
        return job["filepath"]
    stem = job["base"] + ("_" if job["mode"] == "still" else "_anim_")
    pattern = re.compile(re.escape(stem) + r"(\d{3,})(?:\.\w+)?$", re.IGNORECASE)
    number = 0
    try:
        for name in os.listdir(job["folder"]):
            match = pattern.match(name)
            if match:
                number = max(number, int(match.group(1)))
    except OSError:
        pass
    path = os.path.join(job["folder"], f"{stem}{number + 1:03d}")
    if job["mode"] == "still":
        return path
    return os.path.join(path, job["base"] + "_####")


DENOISERS = ("", "OPENIMAGEDENOISE", "OPTIX")
LIMITS = {"width": (4, 32768), "height": (4, 32768), "percent": (1, 400), "samples": (1, 1_000_000)}


def settings_of(job, presets):
    """Size and quality this job renders with. None: not known, left as in the file."""
    if job["quality"] == "custom" and job["custom"]:
        return job["custom"]
    preset = presets.get(job["quality"])
    if preset:
        return {"width": job["size"][0], "height": job["size"][1], "percent": preset["size"],
                "samples": preset["samples" if job["engine"] == "CYCLES" else "eevee"],
                "noise": round(preset["noise"], 5), "denoiser": job["denoiser"]}
    return {"width": job["size"][0], "height": job["size"][1], "percent": job["percent"],
            "samples": max(1, job["samples"]), "noise": job["noise"], "denoiser": job["denoiser"]}


def check_custom(values):
    out = {}
    for name, (low, high) in LIMITS.items():
        out[name] = int(values[name])
        if not low <= out[name] <= high:
            raise ValueError(f"{name.title()} has to be from {low} to {high}")
    out["noise"] = None if values["noise"] is None else float(values["noise"])
    if out["noise"] is not None and not 0.0 <= out["noise"] <= 1.0:
        raise ValueError("Noise threshold has to be from 0 to 1")
    if values["denoiser"] is not None and values["denoiser"] not in DENOISERS:
        raise ValueError("Unknown denoiser")
    out["denoiser"] = values["denoiser"]
    return out


def as_ranges(frames, step):
    out = []
    for frame in sorted(frames):
        if out and frame == out[-1][1] + step:
            out[-1][1] = frame
        else:
            out.append([frame, frame])
    return out


def frame_count(job):
    if job["mode"] == "still":
        return 1
    return max(0, (job["end"] - job["start"]) // max(1, job["step"]) + 1)


def can_have_mp4(job):
    return job["mode"] == "anim" and not job["movie"]


def frames_done(job):
    if job["mode"] == "still":
        return 1 if job["status"] == "done" else 0
    wanted = range(job["start"], job["end"] + 1, max(1, job["step"]))
    return sum(1 for f in set(job["done"]) if f in wanted)


# ---------------------------------------------------------------------------
# The queue
# ---------------------------------------------------------------------------

class Queue:
    def __init__(self, root):
        self.root = root
        self.file = os.path.join(root, "queue.json")
        self.inbox = os.path.join(root, "inbox")
        os.makedirs(self.inbox, exist_ok=True)
        os.makedirs(os.path.join(root, "jobs"), exist_ok=True)
        self.lock = threading.RLock()
        self.jobs = []
        self.settings = {"stuck_minutes": 30, "binary": "", "presets": {}, "devices": None, "mp4": True}
        self.running = False
        self.paused = False
        self.render = None      # Run of the job being rendered
        self.reading = None     # Run of the file being read
        self.encoding = None    # Run of the MP4 being made
        self.last_seen = time.monotonic()  # last request from a page
        self.changed = True
        self.fresh = {}         # job id -> when we looked at the .blend, was it newer
        self.quit = threading.Event()
        self._load()

    # -- storage --

    def _load(self):
        try:
            with open(self.file, encoding="utf-8") as file:
                data = json.load(file)
        except (OSError, ValueError):
            return
        self.settings.update(data.get("settings", {}))
        for values in data.get("jobs", ()):
            if values.get("status") not in STATUSES:
                continue
            job = self.new_job(**values)  # fills in what an older version did not know about
            if "mp4" not in values and job["status"] != "done":
                job["mp4"] = self.settings["mp4"] and can_have_mp4(job)
            if job["mp4_state"] == "making":
                job["mp4_state"] = "wanted"
            self.jobs.append(job)
        for job in self.jobs:
            if job["status"] == "rendering":  # cut off by a restart
                job.update(status="waiting", attempts=0)

    def save(self):
        with self.lock:
            self.changed = False
            write_json(self.file, {"jobs": self.jobs, "settings": self.settings})

    def folder(self, job):
        return os.path.join(self.root, "jobs", job["id"])

    def find(self, job_id):
        return next((j for j in self.jobs if j["id"] == job_id), None)

    # -- adding --

    def new_job(self, **values):
        job = {"id": secrets.token_hex(6), "status": "waiting", "mode": "anim", "name": "",
               "source": "", "blend": "", "scene": "", "camera": "", "start": 1, "end": 1,
               "step": 1, "size": [0, 0], "percent": 100, "engine": "", "samples": 0,
               "movie": False, "auto": True, "folder": "", "base": "", "filepath": "",
               "noise": None, "denoiser": None, "custom": None, "mp4": False, "mp4_state": "", "mp4_file": "", "mp4_error": "", "output": "", "file": "", "quality": "", "done": [], "attempts": 0, "restarts": 0,
               "error": "", "warning": "", "elapsed": 0.0, "pace": 0.0, "thumb": 0,
               "binary": "", "trusted": False, "devices": None, "updating": False, "added": time.time()}
        job.update(values)
        return job

    def take_inbox(self):
        for name in sorted(os.listdir(self.inbox)):
            if not name.endswith(".json"):
                continue
            path = os.path.join(self.inbox, name)
            try:
                with open(path, encoding="utf-8") as file:
                    data = json.load(file)
                os.remove(path)
            except (OSError, ValueError):
                continue
            with self.lock:
                for key in ("presets", "binary", "devices"):
                    if data.get(key):
                        self.settings[key] = data[key]
                if data.get("job"):
                    job = self.new_job(**data["job"])
                    job["mp4"] = self.settings["mp4"] and can_have_mp4(job)
                    self.jobs.append(job)
                self.changed = True

    def add_files(self, paths):
        added = 0
        with self.lock:
            for path in paths:
                path = os.path.abspath(path.strip().strip('"'))
                if not path.lower().endswith(".blend") or not os.path.isfile(path):
                    continue
                self.jobs.append(self.new_job(
                    status="reading", source=path, binary=self.settings["binary"],
                    devices=self.settings["devices"],
                    name=os.path.splitext(os.path.basename(path))[0]))
                added += 1
            self.changed = True
        return added

    def locate(self, dropped):
        """Browsers hide where a dropped file is, so look where files usually come from."""
        folders = {os.path.dirname(j["source"]) for j in self.jobs if j["source"]}
        for config in self._recent_lists():
            try:
                with open(config, encoding="utf-8", errors="replace") as file:
                    folders.update(os.path.dirname(line.strip()) for line in file if line.strip())
            except OSError:
                pass
        found, lost = [], []
        for item in dropped:
            for folder in folders:
                path = os.path.join(folder, item["name"])
                try:
                    stat = os.stat(path)
                except OSError:
                    continue
                if stat.st_size == item["size"] and abs(stat.st_mtime * 1000 - item["modified"]) < 2100:
                    found.append(path)
                    break
            else:
                lost.append(item["name"])
        return found, lost

    @staticmethod
    def _recent_lists():
        import glob
        base = os.environ.get("APPDATA", "")
        places = [os.path.join(base, "Blender Foundation", "Blender")] if base else []
        places += [os.path.expanduser("~/.config/blender"),
                   os.path.expanduser("~/Library/Application Support/Blender")]
        return [p for place in places
                for p in glob.glob(os.path.join(place, "*", "config", "recent-files.txt"))]

    # -- buttons --

    def start(self):
        with self.lock:
            if self.paused and self.render:
                self.render.pause(False)
            self.paused = False
            self.running = True

    def pause(self):
        with self.lock:
            if self.render and not self.paused:
                self.render.pause(True)
                self.paused = True

    def stop(self):
        """Free the graphics card. The job keeps its finished frames."""
        with self.lock:
            self.running = False
            self.paused = False
            if self.render:
                self.render.end("waiting")

    def cancel(self, job):
        with self.lock:
            run = self.render if self.render and self.render.job is job else None
            if run is None and self.reading and self.reading.job is job:
                run = self.reading
            if run:
                self.paused = False
                run.end("cancelled")

    def _drop_mp4(self, job, then=""):
        if self.encoding and self.encoding.job is job:
            self.encoding.end(then)
        job.update(mp4_state=then, mp4_error="")

    def set_mp4(self, job, on):
        """An MP4 of the frames, made when the shot is done. New shots start with the last choice."""
        with self.lock:
            if not can_have_mp4(job):
                raise ValueError("Only image sequences can have an MP4 preview")
            job["mp4"] = self.settings["mp4"] = bool(on)
            if not on and job["mp4_state"] in ("wanted", "making", "failed"):
                self._drop_mp4(job)
            elif on and job["status"] == "done" and job["mp4_state"] in ("", "failed", "done"):
                job.update(mp4_state="wanted", mp4_error="")
            self.changed = True

    def remove(self, job):
        self.cancel(job)
        with self.lock:
            self._drop_mp4(job)
        run = next((r for r in (self.render, self.reading, self.encoding) if r and r.job is job), None)
        if run:
            run.over.wait(10)
        with self.lock:
            if job in self.jobs:
                self.jobs.remove(job)
            self.changed = True
        delete_job_folder(self.folder(job))

    def retry(self, job):
        with self.lock:
            if job["status"] not in ("done", "failed", "cancelled"):
                return
            self._drop_mp4(job)
            if job["status"] == "done":  # again from the start, under a new name
                job.update(done=[], output="", file="", elapsed=0.0)
            job.update(status="waiting" if job["blend"] else "reading",
                       error="", warning="", attempts=0, restarts=0)
            self.changed = True

    def newer(self, job):
        """Has the .blend been saved since this job's snapshot was taken?"""
        now = time.monotonic()
        known = self.fresh.get(job["id"])
        if known is None or now - known[0] > 3.0:
            try:
                answer = bool(job["blend"]) and os.path.getmtime(job["source"]) > os.path.getmtime(job["blend"])
            except OSError:
                answer = False
            known = self.fresh[job["id"]] = (now, answer)
        return known[1]

    def update(self, job):
        """Render the shot from the .blend as it is saved now."""
        with self.lock:
            if job["status"] in ("rendering", "reading"):
                return
            self.fresh.pop(job["id"], None)
            if not self.newer(job):
                raise ValueError("The .blend has not been saved since this shot was queued. Save it in Blender first")
            self._drop_mp4(job)
            job.update(status="reading", updating=True, done=[], output="", file="", elapsed=0.0, pace=0.0,
                       thumb=0, error="", warning="", attempts=0, restarts=0)
            self.changed = True

    def edit(self, job, values):
        with self.lock:
            if job["status"] == "rendering":
                return
            if job["mode"] == "anim" and "start" in values and "end" in values:
                start, end = int(values["start"]), int(values["end"])
                if start > end or max(abs(start), abs(end)) > 1048574:
                    raise ValueError("The first frame has to come before the last")
                job["start"], job["end"] = start, end
            if "quality" in values and not job["done"]:
                quality = values["quality"]
                if quality and quality != "custom" and quality not in self.settings["presets"]:
                    raise ValueError("Unknown quality")
                if quality == "custom" and job["quality"] != "custom":
                    job["custom"] = settings_of(job, self.settings["presets"])
                job["quality"] = quality
            if "custom" in values and not job["done"]:  # changing a value makes it custom
                now = settings_of(job, self.settings["presets"])
                job["custom"] = check_custom({**now, **values["custom"]})
                job["quality"] = "custom"
            self.changed = True

    def move(self, job, index):
        with self.lock:
            self.jobs.remove(job)
            self.jobs.insert(max(0, min(int(index), len(self.jobs))), job)
            self.changed = True

    # -- state for the page --

    def snapshot(self):
        with self.lock:
            jobs = []
            for job in self.jobs:
                item = {k: job[k] for k in (
                    "id", "status", "mode", "name", "source", "scene", "camera", "start", "end",
                    "step", "engine", "quality", "error", "warning", "thumb", "movie", "samples", "restarts")}
                now = item["settings"] = settings_of(job, self.settings["presets"])
                item["size"] = [int(now[side] * now["percent"] / 100) for side in ("width", "height")]
                item["samples"] = now["samples"] if job["samples"] else 0
                item["frames"] = frame_count(job)
                item["finished"] = frames_done(job)
                item["ranges"] = as_ranges(job["done"], max(1, job["step"])) if job["mode"] == "anim" else []
                item["elapsed"] = job["elapsed"]
                item["has_output"] = bool(job["file"])
                item["can_mp4"] = can_have_mp4(job)
                item.update({k: job[k] for k in ("mp4", "mp4_state", "mp4_error")})
                if self.encoding and self.encoding.job is job:
                    item["mp4_part"] = self.encoding.part
                item["newer"] = self.newer(job)
                run = self.render
                if run and run.job is job:
                    item["elapsed"] += run.seconds()
                    item.update(run.progress())
                jobs.append(item)
            return {"running": self.running, "paused": self.paused, "jobs": jobs,
                    "presets": list(self.settings["presets"]),
                    "stuck_minutes": self.settings["stuck_minutes"],
                    "can_add": bool(self.settings["binary"])}

    # -- the loop --

    def loop(self):
        awake = False
        while not self.quit.is_set():
            try:
                self.take_inbox()
                with self.lock:
                    self._advance()
                    if self.changed:
                        self.save()
                    want_awake = (self.render is not None and not self.paused) or self.encoding is not None
                if want_awake != awake:
                    keep_awake(want_awake)
                    awake = want_awake
                if (not self.running and not self.render and not self.reading and not self.encoding
                        and time.monotonic() - self.last_seen > IDLE_QUIT):
                    self.quit.set()
            except Exception:
                import traceback
                traceback.print_exc()
                time.sleep(1)
            self.quit.wait(0.25)
        for run, status in ((self.render, "waiting"), (self.reading, "reading"), (self.encoding, "wanted")):
            if run:
                run.end(status)
                run.over.wait(10)
        self.save()

    def _advance(self):
        if self.reading and self.reading.over.is_set():
            self.reading = None
        if self.reading is None:
            job = next((j for j in self.jobs if j["status"] == "reading"), None)
            if job:
                self.reading = Run(self, job, "read")
        # Beside the next render: it is quick and mostly uses the processor.
        if self.encoding:
            if self.encoding.over.is_set():
                self.encoding = None
            else:
                self.encoding.check_stuck(self.settings["stuck_minutes"])
        if self.encoding is None:
            job = next((j for j in self.jobs if j["mp4_state"] == "wanted" and j["status"] == "done"), None)
            if job:
                self.encoding = Run(self, job, "mp4")
        if self.render:
            if self.render.over.is_set():
                self.render = None
            else:
                self.render.check_stuck(self.settings["stuck_minutes"])
        if self.running and self.render is None:
            job = next((j for j in self.jobs if j["status"] == "waiting"), None)
            if job:
                self.render = Run(self, job, "render")
            elif not any(j["status"] == "reading" for j in self.jobs):
                self.running = False


class Run:
    """One background Blender working on one job."""

    def __init__(self, queue, job, task):
        self.queue, self.job, self.task = queue, job, task
        self.over = threading.Event()
        self.verdict = None     # status to end with when we end it ourselves
        self.error = ""
        self.hopeless = False
        self.finished = False
        self.started = self.active = self.frame_started = time.monotonic()
        self.frozen_at = None
        self.frozen = 0.0
        self.frame = None
        self.part = 0.0         # of the current frame, by samples
        self.note = "Loading"
        self.tail = deque(maxlen=40)
        self.new_frames = 0
        self.process = None

        folder = queue.folder(job)
        os.makedirs(folder, exist_ok=True)
        self.log = open(os.path.join(folder, "log.txt"), "a", encoding="utf-8")
        if task == "render":
            job["status"] = "rendering"
            job["attempts"] += 1
            job["warning"] = ""
            if not job["output"]:
                job["output"] = next_output(job)
            if job["movie"]:
                job["done"] = []  # a video cannot be continued
        elif task == "mp4":
            job.update(mp4_state="making", mp4_error="", mp4_file="")
        queue.changed = True
        try:
            self._launch(folder)
        except OSError as ex:
            self.error, self.hopeless = f"Could not start: {ex.strerror or ex}", True
            self._finish(None)
            return
        threading.Thread(target=self._listen, daemon=True).start()

    def _launch(self, folder):
        job = self.job
        request = {"task": self.task, "thumb": os.path.join(folder, "thumb.jpg")}
        if self.task == "read":
            blend = job["source"]
            request["snapshot"] = os.path.join(folder, "scene.blend")
            if job["updating"]:
                request["keep"] = {"scene": job["scene"], "camera": job["camera"]}
        else:
            blend = job["blend"]
            request.update({k: job[k] for k in ("scene", "mode", "start", "end", "step", "output",
                                                "done", "devices", "source")})
        if self.task == "render":
            request["quality_values"] = self.queue.settings["presets"].get(job["quality"])
            request["custom"] = job["custom"] if job["quality"] == "custom" else None
            os.makedirs(os.path.dirname(job["output"]), exist_ok=True)
            link_cache(job["source"], folder)
        elif self.task == "mp4":
            request["own_folder"] = job["auto"]
        path = os.path.join(folder, "request.json" if self.task != "mp4" else "request_mp4.json")
        write_json(path, request)
        if not os.path.isfile(blend):
            raise FileNotFoundError(2, "the .blend file is gone")
        command = [job["binary"], "-b", "-noaudio", "-y" if job["trusted"] else "-Y"]
        command += [blend, "--python-exit-code", "5", "--python", os.path.join(HERE, "worker.py"), "--", path]
        self.log.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')}  {self.task}  {blend}\n")
        self.process = start_process(command)

    # -- messages --

    def _listen(self):
        for line in self.process.stdout:
            self.active = time.monotonic()
            if line.startswith("@SRQ "):
                try:
                    message = json.loads(line[5:])
                except ValueError:
                    continue
                with self.queue.lock:
                    self._hear(message)
            elif line.strip():
                self.tail.append(line.rstrip())
                self.log.write(line)
        code = self.process.wait()
        with self.queue.lock:
            self._finish(code)

    def _hear(self, message):
        job = self.job
        if "frame" in message:
            self.frame, self.part, self.note = message["frame"], 0.0, "Preparing"
            self.frame_started = time.monotonic()
            self.frozen = 0.0
        if "stats" in message:
            text = message["stats"]
            match = re.search(r"(?:Sample|Rendering|Samples?:?)\s+(\d+)\s*/\s*(\d+)", text, re.IGNORECASE)
            if match and int(match.group(2)):
                self.part = min(1.0, int(match.group(1)) / int(match.group(2)))
                self.note = f"Sample {match.group(1)} of {match.group(2)}"
            else:
                parts = [p.strip() for p in text.split("|")]
                parts = [p for p in parts if p and not re.match(r"(Fra|Mem|Time|Remaining|Peak)\b", p)]
                self.note = parts[0][:80] if parts else self.note
        if "done" in message:
            frame = message["done"]
            if frame not in job["done"]:
                job["done"].append(frame)
            self.new_frames += 1
            pace = message["seconds"]
            job["pace"] = pace if not job["pace"] else job["pace"] * 0.7 + pace * 0.3
            self.part = 0.0
            self.frame_started = time.monotonic()
            self.frozen = 0.0
            self.queue.changed = True
        if message.get("mp4"):
            job["mp4_file"] = message["mp4"]
        if message.get("file"):
            job["file"] = message["file"]
        if message.get("thumb"):
            job["thumb"] += 1
        if "part" in message:
            self.part = message["part"]
        if "warning" in message:
            job["warning"] = message["warning"]
        if "info" in message:
            info = message["info"]
            if job["updating"]:  # what was set up in the queue stays
                info = {k: v for k, v in info.items() if k not in ("start", "end", "step", "name", "source")}
            job.update(info)
            if not job["updating"]:
                job["mp4"] = self.queue.settings["mp4"] and can_have_mp4(job)
            job["blend"] = os.path.join(self.queue.folder(job), "scene.blend")
        if "error" in message:
            self.error, self.hopeless = message["error"], message.get("hopeless", False)
        if "finished" in message:
            self.finished = True

    def _finish_mp4(self, code):
        job = self.job
        if self.finished:
            job["mp4_state"] = "done"
        elif self.verdict is not None:
            job["mp4_state"] = self.verdict
        else:
            job.update(mp4_state="failed", mp4_error=self.error or self._reason(code))
        self.log.write(f"===== mp4 {job['mp4_state']}, exit code {code} {job['mp4_error']}\n")
        self.log.close()
        self.queue.changed = True
        self.over.set()

    def _finish(self, code):
        job = self.job
        if self.task == "mp4":
            self._finish_mp4(code)
            return
        if self.task == "render" and self.finished and job["mp4"] and can_have_mp4(job):
            job["mp4_state"] = "wanted"
        job["elapsed"] += self.seconds(whole=True) if self.task == "render" else 0.0
        if self.finished:
            job["status"] = "done" if self.task == "render" else "waiting"
            job["attempts"] = 0
        elif self.verdict:
            job["status"] = self.verdict
            job["attempts"] = 0
        else:
            job["error"] = self.error or self._reason(code)
            if self.new_frames and not job["movie"]:
                job["attempts"] = 0
            again = self.task == "render" and not self.hopeless and job["attempts"] < MAX_ATTEMPTS
            job["status"] = "waiting" if again else "failed"
            job["restarts"] += again
        if self.task == "read":
            job["updating"] = False
            self.queue.fresh.pop(job["id"], None)
            try:
                os.remove(os.path.join(self.queue.folder(job), "scene.blend1"))
            except OSError:
                pass
        if self.queue.render is self:
            self.queue.paused = False
        self.queue.changed = True
        self.log.write(f"===== {job['status']}, exit code {code} {job['error']}\n")
        self.log.close()
        self.over.set()

    def _reason(self, code):
        text = "\n".join(self.tail)
        if re.search(r"out of (gpu |device )?memory|out_of_memory", text, re.IGNORECASE):
            return "Ran out of memory"
        for line in reversed(self.tail):
            if re.match(r"\s*(Error|Exception)\b", line) or "Error:" in line:
                return line.strip()[:200]
        return "Blender crashed" if code else "Blender stopped early"

    # -- control --

    def pause(self, on):
        if self.process is None or self.process.poll() is not None:
            return
        now = time.monotonic()
        if on and self.frozen_at is None:
            freeze(self.process, True)
            self.frozen_at = now
        elif not on and self.frozen_at is not None:
            freeze(self.process, False)
            gap = now - self.frozen_at
            self.frozen += gap
            self.started += gap
            self.active = now
            self.frozen_at = None

    def end(self, verdict):
        self.verdict = verdict
        if self.process is not None and self.process.poll() is None:
            self.process.kill()

    def check_stuck(self, minutes):
        if minutes and self.frozen_at is None and time.monotonic() - self.active > minutes * 60:
            self.error = f"Nothing happened for {minutes} minutes"
            self.active = time.monotonic()
            self.process.kill()

    # -- numbers --

    def seconds(self, whole=False):
        return max(0.0, (self.frozen_at or time.monotonic()) - self.started)

    def progress(self):
        job = self.job
        frames = frame_count(job)
        now = self.frozen_at or time.monotonic()
        in_frame = max(0.0, now - self.frame_started - self.frozen) if self.frame is not None else 0.0
        left = None
        if job["mode"] == "still" or not job["pace"]:
            if self.part > 0.05:
                each = in_frame / self.part
                left = each - in_frame + each * (frames - 1 - (0 if job["mode"] == "still" else frames_done(job)))
        else:
            left = max(0.0, (frames - frames_done(job)) * job["pace"] - min(in_frame, job["pace"]))
        return {"frame": self.frame, "part": self.part, "note": self.note, "left": left}


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "SeijiRenderQueue"
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _send(self, body, kind="application/json", status=200):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def _local(self):
        """Only pages that really came from this address, not other websites."""
        host = self.headers.get("Host", "")
        if host in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"):
            return True
        self._send({"error": "Not allowed"}, status=403)
        return False

    def do_GET(self):
        if not self._local():
            return
        queue = self.server.queue
        path = self.path.split("?")[0]
        if path == "/":
            queue.last_seen = time.monotonic()
            page = self.server.page.replace("%TOKEN%", self.server.token).replace("%RUN%", self.server.run)
            self._send(page.encode(), "text/html; charset=utf-8")
        elif path == "/ping":
            self._send({"app": "seiji-render-queue", "version": self.server.version})
        elif path == "/state":
            queue.last_seen = time.monotonic()
            self._send({**queue.snapshot(), "run": self.server.run})
        elif path.startswith(("/thumb/", "/log/")):
            _, kind, job_id = path.split("/", 2)
            job = queue.find(job_id)
            name = "thumb.jpg" if kind == "thumb" else "log.txt"
            try:
                with open(os.path.join(queue.folder(job), name), "rb") as file:
                    if kind == "log":
                        size = os.fstat(file.fileno()).st_size
                        file.seek(max(0, size - 400_000))
                    data = file.read()
            except (OSError, TypeError):
                self._send({"error": "Not found"}, status=404)
                return
            self._send(data, "image/jpeg" if kind == "thumb" else "text/plain; charset=utf-8")
        else:
            self._send({"error": "Not found"}, status=404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(min(length, 1_000_000))
        if not self._local():
            return
        if not secrets.compare_digest(self.headers.get("X-Queue-Token", ""), self.server.token):
            self._send({"error": "Not allowed"}, status=403)
            return
        try:
            self._send(self._do(self.path.removeprefix("/api/"), json.loads(body or b"{}")) or {})
        except (ValueError, KeyError, TypeError, AttributeError) as ex:
            self._send({"error": str(ex) or "That did not work"}, status=400)

    def _do(self, action, data):
        queue = self.server.queue
        if action in ("start", "pause", "stop"):
            getattr(queue, action)()
        elif action == "clear":
            for job in [j for j in queue.jobs if j["status"] in ("done", "cancelled")]:
                queue.remove(job)
        elif action == "browse":
            paths = ask_for_files()
            if paths is None:
                return {"ask": True}
            return {"added": queue.add_files(paths)}
        elif action == "add_files":
            return {"added": queue.add_files(data["paths"])}
        elif action == "dropped":
            found, lost = queue.locate(data["files"])
            return {"added": queue.add_files(found), "lost": lost}
        elif action == "settings":
            queue.settings["stuck_minutes"] = max(0, min(1440, int(data["stuck_minutes"])))
            queue.changed = True
        elif action == "mp4":
            job = queue.find(data["id"])
            if job is None:
                raise ValueError("That job is no longer in the queue")
            queue.set_mp4(job, data["on"])
        elif action == "play":
            job = queue.find(data["id"])
            if job is None or not os.path.isfile(job["mp4_file"]):
                raise ValueError("The MP4 is not there any more")
            open_file(job["mp4_file"])
        elif action == "quit":
            queue.quit.set()
        elif action in ("cancel", "remove", "retry", "update", "edit", "move", "open"):
            job = queue.find(data["id"])
            if job is None:
                raise ValueError("That job is no longer in the queue")
            if action == "edit":
                queue.edit(job, data)
            elif action == "move":
                queue.move(job, data["index"])
            elif action == "open":
                path = job["file"] or job["output"]
                if not os.path.exists(os.path.dirname(path)):
                    raise ValueError("That folder no longer exists")
                show_in_folder(path if job["mode"] == "still" or job["movie"] else os.path.dirname(path))
            else:
                getattr(queue, action)(job)
        else:
            raise ValueError("Unknown action")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = not WINDOWS  # on Windows this would let two copies share a port


def only_one(root):
    """A lock file held for as long as this program runs. None if another copy has it."""
    file = open(os.path.join(root, "lock"), "a+")
    try:
        if WINDOWS:
            import msvcrt
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        file.close()
        return None
    return file


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", required=True)
    parser.add_argument("--version", default="")
    args = parser.parse_args()
    os.makedirs(args.dir, exist_ok=True)
    lock = only_one(args.dir)
    if lock is None:
        return
    queue = Queue(args.dir)
    for port in (PORT, 0):
        try:
            server = Server(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    server.queue, server.version = queue, args.version
    server.token = secrets.token_urlsafe(24)
    server.run = secrets.token_hex(6)  # tells open pages that this is another program than before
    with open(os.path.join(HERE, "page.html"), encoding="utf-8") as file:
        server.page = file.read()
    info = os.path.join(args.dir, "server.json")
    write_json(info, {"port": server.server_port, "token": server.token, "pid": os.getpid(),
                      "version": args.version})
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        queue.loop()
    finally:
        try:
            os.remove(info)
        except OSError:
            pass
        lock.close()


if __name__ == "__main__":
    main()
