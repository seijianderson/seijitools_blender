# SPDX-License-Identifier: GPL-3.0-or-later
"""Review Send

Sends a submitted review round straight to Claude, without a chat in between.

Sidebar (N) > Review > Send to Claude:

  * Send To          -> a name such as "hound". Every name is one long-running
                        Claude Code session that keeps what it learned about
                        that asset. Any .blend can send to any name
  * Model, Effort    -> used for the next round that is sent
  * Send When        -> on: the Submit Round button also hands the round to
    Submitting          that session. Claude works on the open file through
                        Blender's MCP server, marks each markup done or not
                        done, and its reply shows up in the panel
  * Open in Claude   -> open that session as a chat in the Claude desktop
    Desktop             app, to read what it did or talk to it. It is the same
                        session, so later rounds carry on from there. Not
                        while a round is being worked on
  * Edit Brief       -> the standing notes that session is given every time:
                        the rules for acting on a round, plus what to know
                        about the asset

Needs Claude Code installed and signed in on this computer, and Blender's MCP
add-on running. Check Setup says what is missing.

Sessions, briefs and replies are kept in ~/.seiji_tools/review/<name>/.
"""

import glob
import json
import os
import shutil
import subprocess
import time
import uuid

import bpy
from bpy.props import EnumProperty, BoolProperty, PointerProperty, StringProperty

from .. import common
from . import review

TOOL = "review_send"
OP_SEND = "view3d.seiji_review_send"
OP_STOP = "view3d.seiji_review_send_stop"
OP_TARGET = "view3d.seiji_review_send_target"
OP_BRIEF = "view3d.seiji_review_send_brief"
OP_REPLY = "view3d.seiji_review_send_reply"
OP_CHECK = "view3d.seiji_review_send_check"
OP_DESKTOP = "view3d.seiji_review_send_desktop"

PREFS = {
    "claude_path": StringProperty(
        name="Claude Code", subtype='FILE_PATH',
        description="The claude program. Leave empty to find it by itself"),
    "mcp_path": StringProperty(
        name="Blender MCP Server", subtype='FILE_PATH',
        description="The blender-mcp program Claude reaches Blender through. Leave empty to find it by itself"),
}

MODELS = (
    ('DEFAULT', "Default", "The model Claude Code is set to"),
    ('fable', "Fable", ""),
    ('opus', "Opus", ""),
    ('sonnet', "Sonnet", ""),
    ('haiku', "Haiku", ""),
)
EFFORTS = (
    ('DEFAULT', "Default", "The effort Claude Code is set to"),
    ('low', "Low", ""),
    ('medium', "Medium", ""),
    ('high', "High", ""),
    ('xhigh', "Extra High", ""),
    ('max', "Max", "Not every model has every level"),
)

NO_WINDOW = 0x08000000 if os.name == "nt" else 0

RULES = """# Acting on a review round

You are sent review rounds from Blender's Review Markup tool (Seiji Tools). The
file is open in a running Blender. Work on it only through the Blender tools.

## Reading a round
- The message lists every markup: its number, meaning, note, and the objects
  under its strokes (and inside them, for closed shapes), with hit counts.
- REMOVE = take this away. ADD = add something here. CHANGE = change this as
  the note says. QUESTION = answer it in the reply and change nothing.
- One markup can have several strokes. They share one note.
- Surface strokes lie on the model, so their points are usable as outlines and
  paths. Paint-over strokes are flat in the view they were drawn in.
- The message gives a Python line that fetches the round with every stroke
  point, and the path of a screen capture per view. Look at the capture before
  changing anything.

## Rules
- Do not save the file. Do not delete objects: move what you replace into a
  collection named <root collection>_replaced, hidden in viewport and render.
- Keep new parts on the same parent, bone, material and collection as the
  parts they replace, and keep the existing naming pattern.
- Keep left and right in step when the part is mirrored.
- Leave the viewport where you found it. Use hide_markups(True) for a clean
  look at the model and hide_markups(False) when done.
- Check your result (closed mesh, no shading faults, the marked places really
  changed) before calling a markup done.
- If a note can be read in two ways and the change would be large, do not
  guess: mark it not done and put your question in the reply.
- After each markup call resolve(uid, 'DONE' or 'CANT', a one-line reply).
- End with a short summary: per markup what you did, what you could not do,
  and anything the user should look at.
"""

ASSET_STUB = """
# About this asset

(Notes for this asset: what it is, its reference, naming, rules to follow.
Claude is given this file with every round.)
"""

_run = {}     # the round that is being worked on
_setup = []   # (ok, text) lines from the last Check Setup


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------

def root_dir():
    return os.path.join(os.path.expanduser("~"), ".seiji_tools", "review")


def _slug(name):
    keep = "".join(c if c.isalnum() or c in "-_" else "_" for c in name.strip())
    return keep or "default"


def target_dir(name, create=True):
    folder = os.path.join(root_dir(), _slug(name))
    if create:
        os.makedirs(folder, exist_ok=True)
    return folder


def _registry_path():
    return os.path.join(root_dir(), "targets.json")


def load_targets():
    try:
        with open(_registry_path(), encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_targets(data):
    os.makedirs(root_dir(), exist_ok=True)
    with open(_registry_path(), "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=1)


def brief_path(name):
    path = os.path.join(target_dir(name), "brief.md")
    if not os.path.isfile(path):
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(RULES + ASSET_STUB)
    return path


def find_claude(context):
    path = bpy.path.abspath(common.tool_pref(context, TOOL, "claude_path", "") or "")
    if path and os.path.isfile(path):
        return path
    found = shutil.which("claude")
    if found:
        return found
    home = os.path.expanduser("~")
    for parts in ((".local", "bin", "claude.exe"), (".local", "bin", "claude"),
                  ("AppData", "Roaming", "npm", "claude.cmd")):
        candidate = os.path.join(home, *parts)
        if os.path.isfile(candidate):
            return candidate
    return ""


def find_mcp(context):
    path = bpy.path.abspath(common.tool_pref(context, TOOL, "mcp_path", "") or "")
    if path and os.path.isfile(path):
        return path
    found = shutil.which("blender-mcp")
    if found:
        return found
    # The copy the Claude desktop app installed with its Blender extension.
    local = os.environ.get("LOCALAPPDATA", "")
    hits = glob.glob(os.path.join(local, "Claude-Data", "*", "Claude Extensions", "*blender-mcp*",
                                  ".venv", "Scripts", "blender-mcp.exe"))
    return max(hits, key=os.path.getmtime) if hits else ""


# ---------------------------------------------------------------------------
# The message
# ---------------------------------------------------------------------------

def _names(counts, limit=6):
    ranked = sorted(counts.items(), key=lambda item: -item[1])
    text = ", ".join("%s (%d)" % item for item in ranked[:limit])
    if len(ranked) > limit:
        text += ", and %d more" % (len(ranked) - limit)
    return text


def build_prompt(scene, round_no):
    data = review.export(scene, round_no)
    module = review.__name__
    lines = [
        "Review round %d." % round_no,
        "File, open in Blender now: %s" % (data["file"] or "(not saved yet)"),
        "Scene: %s" % scene.name,
        "",
        "In Blender's Python:",
        "    import sys; rv = sys.modules[%r]" % module,
        "    rv.export(round_no=%d, points=True)   # this round with every stroke point" % round_no,
        "    rv.show_view(view_uid)               # put the viewport on a marked-up view",
        "    rv.hide_markups(True / False)        # hide or show the strokes",
        "    rv.resolve(markup_uid, 'DONE' or 'CANT', reply)",
        "",
    ]
    markups = {}
    order = []
    for view in data["views"]:
        for stroke in view["strokes"]:
            uid = stroke["markup"]
            if uid not in markups:
                markups[uid] = {"number": stroke["number"], "verb": stroke["verb"],
                                "note": stroke["note"], "status": stroke["status"], "strokes": []}
                order.append(uid)
            markups[uid]["strokes"].append((view, stroke))
    for uid in order:
        markup = markups[uid]
        lines.append("Markup %d  %s  uid %s  status %s" % (
            markup["number"], markup["verb"], uid, markup["status"]))
        lines.append("  Note: %s" % (markup["note"] or "(none)"))
        for view, stroke in markup["strokes"]:
            kind = "surface" if stroke["mode"] == 'SURFACE' else "paint-over"
            shape = stroke["tool"].lower() + (", closed" if stroke["closed"] else "")
            lines.append("  - %s %s, view %d (view uid %s)" % (kind, shape, view["view"], view["uid"]))
            targets = stroke["targets"]
            if targets.get("on"):
                lines.append("      on: " + _names(targets["on"]))
            if targets.get("inside"):
                lines.append("      inside: " + _names(targets["inside"]))
        lines.append("")
    captures = [(view["view"], view["capture"]) for view in data["views"] if view["capture"]]
    if captures:
        lines.append("Captures of the marked-up views:")
        lines.extend("  view %d: %s" % item for item in captures)
        lines.append("")
    lines.append("Act on every open markup, resolve each one, and end with the summary.")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Running
# ---------------------------------------------------------------------------

def is_running():
    return bool(_run) and _run["proc"].poll() is None


def build_command(context, scene, name, entry, folder):
    settings = scene.seiji_review_send
    mcp_json = os.path.join(folder, "mcp.json")
    with open(mcp_json, "w", encoding="utf-8") as handle:
        json.dump({"mcpServers": {"blender": {"command": find_mcp(context), "args": []}}}, handle, indent=1)
    cmd = [find_claude(context), "-p", "Act on the review round given on standard input.",
           "--output-format", "json",
           "--mcp-config", mcp_json, "--strict-mcp-config",
           "--tools", "Read",
           "--allowedTools", "mcp__blender,Read",
           "--add-dir", review.review_dir(),
           "--append-system-prompt-file", brief_path(name)]
    if entry.get("started"):
        cmd += ["--resume", entry["session"]]
    else:
        cmd += ["--session-id", entry["session"], "--name", "review-" + _slug(name)]
    if settings.model != 'DEFAULT':
        cmd += ["--model", settings.model]
    if settings.effort != 'DEFAULT':
        cmd += ["--effort", settings.effort]
    return cmd


def launch(context, scene, round_no):
    name = scene.seiji_review_send.target.strip()
    targets = load_targets()
    entry = targets.setdefault(name, {"session": str(uuid.uuid4()), "started": False})
    save_targets(targets)
    folder = target_dir(name)
    prompt = os.path.join(folder, "prompt.txt")
    with open(prompt, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(build_prompt(scene, round_no))
    cmd = build_command(context, scene, name, entry, folder)
    out_path = os.path.join(folder, "run_out.json")
    err_path = os.path.join(folder, "run_err.txt")
    with open(prompt, "rb") as stdin, open(out_path, "wb") as out, open(err_path, "wb") as err:
        proc = subprocess.Popen(cmd, cwd=folder, stdin=stdin, stdout=out, stderr=err,
                                creationflags=NO_WINDOW)
    _run.clear()
    _run.update(proc=proc, name=name, round=round_no, start=time.time(), folder=folder,
                out=out_path, err=err_path, file=os.path.basename(bpy.data.filepath))
    if not bpy.app.timers.is_registered(_poll):
        bpy.app.timers.register(_poll, first_interval=1.0)
    return cmd


def _read(path, limit=200000):
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            return handle.read(limit)
    except OSError:
        return ""


def _finish():
    run = dict(_run)
    _run.clear()
    raw = _read(run["out"]).strip()
    errors = _read(run["err"]).strip()
    ok = False
    text = ""
    cost = None
    try:
        data = json.loads(raw)
        if isinstance(data, list):  # a list of messages: the result is the last one
            data = next((m for m in reversed(data) if isinstance(m, dict) and m.get("type") == "result"), {})
        text = str(data.get("result") or "")
        ok = not data.get("is_error") and run["proc"].returncode == 0
        cost = data.get("total_cost_usd")
    except (ValueError, AttributeError):
        text = raw
    if not text:
        text = errors or "Claude ended without a reply (exit code %s)." % run["proc"].returncode
    targets = load_targets()
    entry = targets.setdefault(run["name"], {"session": str(uuid.uuid4()), "started": False})
    everything = (raw + " " + errors).lower()
    if ok:
        entry["started"] = True
    elif entry.get("started") and "no conversation found" in everything:
        # The session is gone: the next round starts a new one.
        entry["session"] = str(uuid.uuid4())
        entry["started"] = False
        text = "The stored session could not be found, so the next round starts a new one.\n" + text
    entry["last"] = {"round": run["round"], "ok": ok, "file": run["file"], "cost": cost,
                     "seconds": int(time.time() - run["start"]),
                     "when": time.strftime("%Y-%m-%d %H:%M")}
    save_targets(targets)
    with open(os.path.join(run["folder"], "reply.md"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write("# %s, round %d (%s)\n\n%s\n" % (run["name"], run["round"], entry["last"]["when"], text))
    review._live["hide"] = False  # in case Claude left the markups hidden
    review._cache.clear()  # statuses changed from outside
    review._redraw_all()


def _poll():
    if not _run:
        return None
    if _run["proc"].poll() is None:
        review._redraw_all()
        return 1.0
    try:
        _finish()
    except Exception:
        import traceback
        traceback.print_exc()
        _run.clear()
    return None


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------

class SeijiReviewSend(bpy.types.PropertyGroup):
    target: StringProperty(
        name="Send To",
        description="Name of the Claude session that gets this file's rounds, for example the asset's name")
    model: EnumProperty(name="Model", items=MODELS, default='DEFAULT')
    effort: EnumProperty(name="Effort", items=EFFORTS, default='DEFAULT')
    auto: BoolProperty(
        name="Send When Submitting", default=True,
        description="Submit Round also hands the round to this session")


def _latest_submitted(st):
    rounds = [v.round_no for v in st.views if v.submitted and len(v.strokes)]
    return max(rounds) if rounds else 0


def _problem(context, scene):
    """Why a round cannot be sent right now, or ""."""
    if is_running():
        return "Claude is still working on round %d" % _run["round"]
    if not scene.seiji_review_send.target.strip():
        return "fill in Send To first, for example the asset's name"
    if not find_claude(context):
        return "Claude Code was not found on this computer, see Check Setup"
    if not find_mcp(context):
        return "Blender's MCP server program was not found, see Check Setup"
    return ""


def _send(context, round_no):
    """Hand a round to Claude. Returns the text to report."""
    scene = context.scene
    problem = _problem(context, scene)
    if problem:
        return "Not sent: " + problem
    try:
        launch(context, scene, round_no)
    except OSError as error:
        return "Not sent: could not start Claude (%s)" % error
    return "Round %d sent to %s" % (round_no, scene.seiji_review_send.target.strip())


def _submit_hook(context, round_no):
    settings = context.scene.seiji_review_send
    if settings.auto and settings.target.strip():
        return _send(context, round_no)
    return None


def _submit_label(context):
    settings = context.scene.seiji_review_send
    if settings.auto and settings.target.strip():
        return "Submit and Send to " + settings.target.strip()
    return None


def _open_in_editor(path):
    """Show a text file. Not through the file's own association: .md often has none."""
    if os.name == "nt":
        subprocess.Popen(["notepad.exe", path])
    else:
        bpy.ops.wm.path_open(filepath=path)


class VIEW3D_OT_seiji_review_send(bpy.types.Operator):
    """Hand the last submitted round to Claude again"""
    bl_idname = OP_SEND
    bl_label = "Send to Claude"

    def execute(self, context):
        round_no = _latest_submitted(context.scene.seiji_review)
        if not round_no:
            self.report({'WARNING'}, "There is no submitted round to send")
            return {'CANCELLED'}
        message = _send(context, round_no)
        if message.startswith("Not sent"):
            self.report({'WARNING'}, message)
            return {'CANCELLED'}
        self.report({'INFO'}, message)
        return {'FINISHED'}


class VIEW3D_OT_seiji_review_send_stop(bpy.types.Operator):
    """Stop Claude. What it already changed in the file stays"""
    bl_idname = OP_STOP
    bl_label = "Stop"

    def execute(self, context):
        if is_running():
            pid = _run["proc"].pid
            if os.name == "nt":  # with the programs it started
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                               capture_output=True, creationflags=NO_WINDOW)
            else:
                _run["proc"].terminate()
        return {'FINISHED'}


class VIEW3D_OT_seiji_review_send_target(bpy.types.Operator):
    """Send this file's rounds to this session"""
    bl_idname = OP_TARGET
    bl_label = "Use Session"

    name: StringProperty()

    def execute(self, context):
        context.scene.seiji_review_send.target = self.name
        return {'FINISHED'}


class VIEW3D_MT_seiji_review_send_targets(bpy.types.Menu):
    bl_label = "Sessions"

    def draw(self, context):
        names = sorted(load_targets())
        if not names:
            self.layout.label(text="No sessions yet. Type a name")
        for name in names:
            self.layout.operator(OP_TARGET, text=name).name = name


class VIEW3D_OT_seiji_review_send_brief(bpy.types.Operator):
    """Open the standing notes this session is given with every round"""
    bl_idname = OP_BRIEF
    bl_label = "Edit Brief"

    def execute(self, context):
        name = context.scene.seiji_review_send.target.strip()
        if not name:
            self.report({'WARNING'}, "Fill in Send To first")
            return {'CANCELLED'}
        _open_in_editor(brief_path(name))
        return {'FINISHED'}


class VIEW3D_OT_seiji_review_send_reply(bpy.types.Operator):
    """Open Claude's full reply to the last round"""
    bl_idname = OP_REPLY
    bl_label = "Open Reply"

    def execute(self, context):
        name = context.scene.seiji_review_send.target.strip()
        path = os.path.join(target_dir(name, create=False), "reply.md")
        if not os.path.isfile(path):
            self.report({'INFO'}, "No reply yet")
            return {'CANCELLED'}
        _open_in_editor(path)
        return {'FINISHED'}


class VIEW3D_OT_seiji_review_send_desktop(bpy.types.Operator):
    """Open this session as a chat in the Claude desktop app. It stays the same session, so later rounds carry on from it"""
    bl_idname = OP_DESKTOP
    bl_label = "Open in Claude Desktop"

    def execute(self, context):
        name = context.scene.seiji_review_send.target.strip()
        entry = load_targets().get(name)
        if not entry or not entry.get("started"):
            self.report({'WARNING'}, "This session has not worked on a round yet")
            return {'CANCELLED'}
        if is_running():
            self.report({'WARNING'}, "Wait until Claude has finished the round it is working on")
            return {'CANCELLED'}
        exe = find_claude(context)
        if not exe:
            self.report({'ERROR'}, "Claude Code was not found on this computer. See Check Setup")
            return {'CANCELLED'}
        # Needs a console of its own: it refuses to run with its output captured.
        # The console closes by itself, and stays open only to show an error.
        command = [exe, "--desktop", "--resume", entry["session"]]
        try:
            if os.name == "nt":
                subprocess.Popen(["cmd", "/c"] + command + ["||", "pause"], cwd=target_dir(name),
                                 creationflags=subprocess.CREATE_NEW_CONSOLE)
            else:
                subprocess.Popen(command, cwd=target_dir(name))
        except OSError as error:
            self.report({'ERROR'}, "Could not open the session: %s" % error)
            return {'CANCELLED'}
        self.report({'INFO'}, "Opening the %s session in Claude Desktop" % name)
        return {'FINISHED'}


class VIEW3D_OT_seiji_review_send_check(bpy.types.Operator):
    """Check that everything needed to send rounds to Claude is there"""
    bl_idname = OP_CHECK
    bl_label = "Check Setup"

    def execute(self, context):
        _setup.clear()
        exe = find_claude(context)
        _setup.append((bool(exe), "Claude Code: " + (exe or "not found. Install it, or set its path in the add-on preferences")))
        if exe:
            signed_in = False
            try:
                result = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, timeout=30,
                                        stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
                signed_in = bool(json.loads(result.stdout).get("loggedIn"))
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            _setup.append((signed_in, "Signed in" if signed_in else
                           "Not signed in. Run claude in a terminal once and sign in"))
        mcp = find_mcp(context)
        _setup.append((bool(mcp), "Blender MCP program: " + (mcp or "not found")))
        server = False
        try:
            import importlib
            import sys
            for key, module in list(sys.modules.items()):
                if key.endswith(".mcp.mcp_to_blender_server"):
                    server = bool(module.is_running())
        except Exception:
            pass
        _setup.append((server, "Blender's MCP add-on is running" if server else
                       "Blender's MCP add-on is not running. Start it in its preferences"))
        good = all(ok for ok, _text in _setup)
        self.report({'INFO'} if good else {'WARNING'}, "Ready to send" if good else "Setup is not complete, see the panel")
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Panel
# ---------------------------------------------------------------------------

def _wrap(text, width):
    for paragraph in text.splitlines():
        words = paragraph.split()
        line = ""
        for word in words:
            if line and len(line) + 1 + len(word) > width:
                yield line
                line = word
            else:
                line = (line + " " + word) if line else word
        yield line


class VIEW3D_PT_seiji_review_send(bpy.types.Panel):
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Review"
    bl_label = "Send to Claude"
    bl_order = 10  # below Review Markup

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        st = scene.seiji_review
        settings = scene.seiji_review_send
        name = settings.target.strip()

        row = layout.row(align=True)
        row.prop(settings, "target", text="")
        row.menu("VIEW3D_MT_seiji_review_send_targets", text="", icon='DOWNARROW_HLT')
        col = layout.column(align=True)
        col.prop(settings, "model")
        col.prop(settings, "effort")

        if is_running():
            seconds = int(time.time() - _run["start"])
            box = layout.box()
            box.label(text="Claude is working on round %d" % _run["round"], icon='SORTTIME')
            box.label(text="%s, %d:%02d" % (_run["name"], seconds // 60, seconds % 60))
            box.operator(OP_STOP, icon='CANCEL')
        else:
            layout.prop(settings, "auto")
            latest = _latest_submitted(st)
            if latest:
                layout.operator(OP_SEND, text="Send Round %d Again" % latest, icon='PLAY')

        last = load_targets().get(name, {}).get("last") if name else None
        if last and not is_running():
            box = layout.box()
            box.label(text="Round %d, %s" % (last["round"], "done" if last["ok"] else "did not finish"),
                      icon='CHECKMARK' if last["ok"] else 'ERROR')
            path = os.path.join(target_dir(name, create=False), "reply.md")
            body = _read(path, 4000).split("\n", 2)[-1].strip()
            width = max(20, int(context.region.width / (7.0 * context.preferences.system.ui_scale)))
            lines = list(_wrap(body, width))
            column = box.column(align=True)
            column.scale_y = 0.8
            for line in lines[:10]:
                column.label(text=line)
            if len(lines) > 10:
                column.label(text="...")
            box.operator(OP_REPLY, icon='TEXT')
            box.operator(OP_DESKTOP, icon='WINDOW')

        row = layout.row(align=True)
        row.operator(OP_BRIEF, icon='TEXT')
        row.operator(OP_CHECK, icon='VIEWZOOM')
        for ok, text in _setup:
            column = layout.column(align=True)
            column.scale_y = 0.8
            first = True
            for line in _wrap(text, 38):
                column.label(text=line, icon=('CHECKMARK' if ok else 'ERROR') if first else 'BLANK1')
                first = False


_classes = (
    SeijiReviewSend,
    VIEW3D_OT_seiji_review_send,
    VIEW3D_OT_seiji_review_send_stop,
    VIEW3D_OT_seiji_review_send_target,
    VIEW3D_MT_seiji_review_send_targets,
    VIEW3D_OT_seiji_review_send_brief,
    VIEW3D_OT_seiji_review_send_reply,
    VIEW3D_OT_seiji_review_send_check,
    VIEW3D_OT_seiji_review_send_desktop,
    VIEW3D_PT_seiji_review_send,
)
_state = {"classes": [], "prop": False}


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
        _state["classes"].append(cls)
    bpy.types.Scene.seiji_review_send = PointerProperty(type=SeijiReviewSend)
    _state["prop"] = True
    review.SUBMIT_HOOKS.append(_submit_hook)
    review.SUBMIT_LABELS.append(_submit_label)


def unregister():
    for hooks, hook in ((review.SUBMIT_HOOKS, _submit_hook), (review.SUBMIT_LABELS, _submit_label)):
        if hook in hooks:
            hooks.remove(hook)
    if bpy.app.timers.is_registered(_poll):
        bpy.app.timers.unregister(_poll)
    _run.clear()  # a round that is being worked on carries on; only the panel loses track of it
    _setup.clear()
    if _state["prop"]:
        del bpy.types.Scene.seiji_review_send
        _state["prop"] = False
    for cls in reversed(_state["classes"]):
        bpy.utils.unregister_class(cls)
    _state["classes"].clear()
