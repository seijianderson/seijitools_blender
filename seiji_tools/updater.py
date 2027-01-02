# SPDX-License-Identifier: GPL-3.0-or-later
"""Updates

At the top of Preferences > Add-ons > Seiji Tools:

  * Check for Updates  -> looks up the latest release on GitHub
  * Install <version>  -> downloads that release's zip and installs it over
                          this copy. Shortcuts and settings are kept

Nothing is looked up or downloaded until a button is pressed, and not at all
while Blender is set to work offline.
"""

import functools
import json
import os
import tomllib
import traceback
import urllib.request
import zipfile

import bpy

REPO = "seijianderson/seijitools_blender"
LATEST = "https://api.github.com/repos/%s/releases/latest" % REPO
DOWNLOADS = "https://github.com/%s/releases/download/" % REPO
EXTENSION_ID = "seiji_tools"

OP_CHECK = "preferences.seiji_tools_update_check"
OP_INSTALL = "preferences.seiji_tools_update_install"

_state = {"checked": False, "version": (), "url": "", "page": "", "error": "", "busy": False}


def parse_version(text):
    parts = []
    for piece in str(text).strip().lstrip("vV").split("."):
        digits = "".join(c for c in piece if c.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def version_text(version):
    return ".".join(str(n) for n in version)


def installed_version():
    try:
        with open(os.path.join(os.path.dirname(__file__), "blender_manifest.toml"), "rb") as handle:
            return parse_version(tomllib.load(handle)["version"])
    except (OSError, KeyError, ValueError):
        return ()


def _repo_module():
    """The extension repository this copy is installed in, or "" when it is not an extension."""
    parts = (__package__ or "").split(".")
    return parts[1] if len(parts) >= 3 and parts[0] == "bl_ext" else ""


def _fetch(url):
    request = urllib.request.Request(url, headers={
        "User-Agent": "seiji-tools-updater", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def latest_release():
    """-> (version, zip url, release page). Raises OSError or ValueError."""
    data = json.loads(_fetch(LATEST))
    asset = next((a for a in data.get("assets", []) if str(a.get("name", "")).endswith(".zip")), None)
    if asset is None:
        raise ValueError("the latest release has no zip attached")
    url = str(asset.get("browser_download_url", ""))
    if not url.startswith(DOWNLOADS):
        raise ValueError("the latest release points somewhere unexpected")
    return parse_version(data["tag_name"]), url, str(data.get("html_url", ""))


def verify(path, version):
    """Raise ValueError unless this zip is Seiji Tools in that version."""
    try:
        with zipfile.ZipFile(path) as archive:
            manifest = tomllib.loads(archive.read("blender_manifest.toml").decode("utf-8"))
    except (OSError, KeyError, zipfile.BadZipFile, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ValueError("the download is not a Blender extension (%s)" % error)
    if manifest.get("id") != EXTENSION_ID:
        raise ValueError("the download is not Seiji Tools")
    if parse_version(manifest.get("version", "")) != version:
        raise ValueError("the zip is version %s, not %s" % (manifest.get("version"), version_text(version)))


def download(url, version):
    path = os.path.join(bpy.app.tempdir, "seiji_tools-%s.zip" % version_text(version))
    with open(path, "wb") as handle:
        handle.write(_fetch(url))
    verify(path, version)
    return path


def _install(path, repo):
    """Timer callback. Replaces this very add-on, so it runs outside any of its operators."""
    try:
        window = bpy.context.window_manager.windows[0]
        with bpy.context.temp_override(window=window):
            bpy.ops.extensions.package_install_files(
                filepath=path, repo=repo, enable_on_install=True, overwrite=True)
    except Exception:
        traceback.print_exc()
        _state["error"] = "The update could not be installed, see the console"
    _state["busy"] = False
    return None


def install_later(path):
    repo = _repo_module()
    if not repo:
        raise ValueError("this copy was not installed as an extension, install the zip by hand")
    _state["busy"] = True
    bpy.app.timers.register(functools.partial(_install, path, repo), first_interval=0.2)


def _offline():
    if bpy.app.online_access:
        return ""
    return "Blender is set to work offline. Turn on Allow Online Access in Preferences > System"


class PREFERENCES_OT_seiji_tools_update_check(bpy.types.Operator):
    """Look up the latest Seiji Tools release on GitHub"""
    bl_idname = OP_CHECK
    bl_label = "Check for Updates"

    def execute(self, context):
        _state.update(checked=False, error=_offline())
        if not _state["error"]:
            try:
                _state["version"], _state["url"], _state["page"] = latest_release()
                _state["checked"] = True
            except (OSError, ValueError, KeyError) as error:
                _state["error"] = "Could not get the latest release: %s" % error
        if _state["error"]:
            self.report({'WARNING'}, _state["error"])
            return {'CANCELLED'}
        if _state["version"] > installed_version():
            self.report({'INFO'}, "Seiji Tools %s is available" % version_text(_state["version"]))
        else:
            self.report({'INFO'}, "Seiji Tools is up to date")
        return {'FINISHED'}


class PREFERENCES_OT_seiji_tools_update_install(bpy.types.Operator):
    """Download this version and install it over the current one. Shortcuts and settings are kept"""
    bl_idname = OP_INSTALL
    bl_label = "Install Update"

    @classmethod
    def poll(cls, context):
        return _state["checked"] and bool(_state["url"]) and not _state["busy"]

    def execute(self, context):
        _state["error"] = _offline()
        if not _state["error"]:
            try:
                install_later(download(_state["url"], _state["version"]))
            except (OSError, ValueError) as error:
                _state["error"] = "Could not update: %s" % error
        if _state["error"]:
            self.report({'WARNING'}, _state["error"])
            return {'CANCELLED'}
        self.report({'INFO'}, "Installing Seiji Tools %s" % version_text(_state["version"]))
        return {'FINISHED'}


def draw(layout):
    current = installed_version()
    newer = _state["checked"] and _state["version"] > current
    box = layout.box()
    row = box.row()
    row.label(text="Seiji Tools %s" % version_text(current))
    if _state["busy"]:
        row.label(text="Installing %s..." % version_text(_state["version"]), icon='SORTTIME')
    elif newer:
        row.operator(OP_INSTALL, text="Install %s" % version_text(_state["version"]), icon='IMPORT')
        if _state["page"]:
            row.operator("wm.url_open", text="What's New", icon='URL').url = _state["page"]
    else:
        if _state["checked"]:
            row.label(text="This is the latest version", icon='CHECKMARK')
        row.operator(OP_CHECK, icon='FILE_REFRESH')
    if _state["error"]:
        row = box.row()
        row.alert = True
        row.label(text=_state["error"], icon='ERROR')


_classes = (PREFERENCES_OT_seiji_tools_update_check, PREFERENCES_OT_seiji_tools_update_install)
_registered = []


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
        _registered.append(cls)


def unregister():
    for cls in reversed(_registered):
        bpy.utils.unregister_class(cls)
    _registered.clear()
