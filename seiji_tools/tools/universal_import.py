"""Universal Import: File > Import > All Supported Formats.

Opens one file browser showing every importable format, with a format filter
dropdown and the matching importer's own options (plus presets) in the
browser's side panel. Each selected file is then handed to Blender's native
importer for its extension.

How the options work: at runtime the add-on reads the property list of each
native importer (via its RNA definition) and mirrors it into a generated
PropertyGroup, so the options always match the Blender version you are running.
Presets use the same files as the native dialogs
(presets/operator/<importer id>/*.py), so presets saved here show up in the
native import dialogs and vice versa.
"""

import ast
import os
import traceback

import bpy
from bpy.props import (
    BoolProperty,
    BoolVectorProperty,
    CollectionProperty,
    EnumProperty,
    FloatProperty,
    FloatVectorProperty,
    IntProperty,
    IntVectorProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import Menu, Operator, OperatorFileListElement, PropertyGroup, WindowManager
from bpy_extras.io_utils import ImportHelper

# ---------------------------------------------------------------------------
# Format table
# ---------------------------------------------------------------------------
# key -> (label, candidate operator ids in order of preference, extensions)
# The first candidate that exists in the running Blender is used, so renamed or
# moved importers keep working. Formats with no available importer are skipped.
FORMATS = {
    "OBJ": ("Wavefront (.obj)", ("wm.obj_import", "import_scene.obj"), (".obj",)),
    "FBX": ("FBX (.fbx)", ("wm.fbx_import", "import_scene.fbx"), (".fbx",)),
    "GLTF": ("glTF 2.0 (.glb/.gltf)", ("import_scene.gltf",), (".glb", ".gltf")),
    "USD": ("Universal Scene Description (.usd*)", ("wm.usd_import",),
            (".usd", ".usda", ".usdc", ".usdz")),
    "ABC": ("Alembic (.abc)", ("wm.alembic_import",), (".abc",)),
    "STL": ("STL (.stl)", ("wm.stl_import", "import_mesh.stl"), (".stl",)),
    "PLY": ("Stanford PLY (.ply)", ("wm.ply_import", "import_mesh.ply"), (".ply",)),
    "DAE": ("Collada (.dae)", ("wm.collada_import",), (".dae",)),
    "X3D": ("X3D / VRML (.x3d/.wrl)", ("import_scene.x3d",), (".x3d", ".wrl")),
    "BVH": ("Motion Capture (.bvh)", ("import_anim.bvh",), (".bvh",)),
    "SVG": ("Scalable Vector Graphics (.svg)", ("import_curve.svg",), (".svg",)),
    "VDB": ("OpenVDB (.vdb)", ("object.volume_import",), (".vdb",)),
}

EXT_TO_KEY = {ext: key for key, (_l, _o, exts) in FORMATS.items() for ext in exts}

# Properties that are file-selection plumbing, not import options.
_SKIP_IDS = {
    "rna_type", "name", "filepath", "directory", "files", "filename",
    "hide_props_region", "check_existing", "relative_path",
}

_RESOLVED = {}          # key -> idname of the native importer in use
_FMT = {}               # key -> metadata about the generated option group
_STATE = {"key": None}  # format whose options the side panel is showing
_ITEMS_CACHE = []       # keeps dynamic enum item strings alive


# ---------------------------------------------------------------------------
# Native importer lookup
# ---------------------------------------------------------------------------
def _get_op(idname):
    """Return the bpy.ops callable for 'category.name', or None if it doesn't exist."""
    category, name = idname.split(".", 1)
    submodule = getattr(bpy.ops, category, None)
    op = getattr(submodule, name, None) if submodule is not None else None
    if op is None:
        return None
    try:
        op.get_rna_type()
    except (KeyError, RuntimeError, AttributeError):
        return None
    return op


def _refresh():
    """Re-detect which native importers exist in this Blender session."""
    _RESOLVED.clear()
    for key, (_label, candidates, _exts) in FORMATS.items():
        for idname in candidates:
            if _get_op(idname) is not None:
                _RESOLVED[key] = idname
                break


def _glob_for(keys):
    exts = []
    for k in keys:
        exts.extend(FORMATS[k][2])
    return ";".join("*" + e for e in exts)


def _filter_items(self, context):
    global _ITEMS_CACHE
    items = [("ALL", "All Supported Formats", "Show every importable file type")]
    items += [(k, FORMATS[k][0], "") for k in _RESOLVED]
    _ITEMS_CACHE = items
    return _ITEMS_CACHE


def _update_filter(self, context):
    if self.format_filter == "ALL":
        self.filter_glob = _glob_for(list(_RESOLVED))
    else:
        self.filter_glob = _glob_for([self.format_filter])


# ---------------------------------------------------------------------------
# Mirroring native importer options into generated PropertyGroups
# ---------------------------------------------------------------------------
def _annotation_for(prop):
    """Build a bpy.props definition mirroring an RNA property, or None if unsupported."""
    kind = prop.type
    common = {
        "name": prop.name or prop.identifier.replace("_", " ").title(),
        "description": prop.description,
    }
    length = getattr(prop, "array_length", 0)
    dims = tuple(getattr(prop, "array_dimensions", (0, 0, 0)))
    if length and any(dims[1:]):
        return None  # matrices and other multi-dimensional arrays
    try:
        if kind == "BOOLEAN":
            if length:
                return BoolVectorProperty(size=length, default=tuple(prop.default_array), **common)
            return BoolProperty(default=prop.default, **common)
        if kind == "INT":
            ranges = dict(min=prop.hard_min, max=prop.hard_max,
                          soft_min=prop.soft_min, soft_max=prop.soft_max, step=prop.step)
            if length:
                return IntVectorProperty(size=length, default=tuple(prop.default_array),
                                         subtype=prop.subtype, **ranges, **common)
            return IntProperty(default=prop.default, subtype=prop.subtype, **ranges, **common)
        if kind == "FLOAT":
            ranges = dict(min=prop.hard_min, max=prop.hard_max,
                          soft_min=prop.soft_min, soft_max=prop.soft_max,
                          step=prop.step, precision=prop.precision, unit=prop.unit)
            if length:
                return FloatVectorProperty(size=length, default=tuple(prop.default_array),
                                           subtype=prop.subtype, **ranges, **common)
            return FloatProperty(default=prop.default, subtype=prop.subtype, **ranges, **common)
        if kind == "STRING":
            return StringProperty(default=prop.default, subtype=prop.subtype, **common)
        if kind == "ENUM":
            items = [
                (i.identifier, i.name, i.description, i.icon if i.icon != "NONE" else "", i.value)
                for i in prop.enum_items
                if i.identifier
            ]
            if not items:
                return None
            if prop.is_enum_flag:
                return EnumProperty(items=items, default=set(prop.default_flag),
                                    options={"ENUM_FLAG"}, **common)
            return EnumProperty(items=items, default=prop.default, **common)
    except (TypeError, ValueError, AttributeError, RuntimeError):
        return None
    return None  # pointers, collections, ...


def _drop_format(key):
    meta = _FMT.pop(key, None)
    if meta is None:
        return
    try:
        delattr(WindowManager, meta["attr"])
    except AttributeError:
        pass
    try:
        bpy.utils.unregister_class(meta["cls"])
    except (RuntimeError, ValueError):
        pass


def _ensure_format(key):
    """Build (or rebuild) the option group that mirrors this format's native importer."""
    idname = _RESOLVED.get(key)
    if idname is None:
        return
    if key in _FMT and _FMT[key]["idname"] == idname:
        return
    _drop_format(key)
    try:
        rna = _get_op(idname).get_rna_type()
        annotations, order, flags, arrays, no_preset = {}, [], set(), set(), set()
        for prop in rna.properties:
            pid = prop.identifier
            if pid in _SKIP_IDS or pid.startswith(("filter_", "_")):
                continue
            if getattr(prop, "is_hidden", False) or prop.is_readonly:
                continue
            annotation = _annotation_for(prop)
            if annotation is None:
                continue
            annotations[pid] = annotation
            order.append(pid)
            if prop.type == "ENUM" and prop.is_enum_flag:
                flags.add(pid)
            if getattr(prop, "array_length", 0) and prop.type != "ENUM":
                arrays.add(pid)
            if getattr(prop, "is_skip_preset", False):
                no_preset.add(pid)

        cls = type(f"UNIVERSALIMPORT_PG_{key}", (PropertyGroup,), {"__annotations__": annotations})
        bpy.utils.register_class(cls)
        attr = f"universal_import_{key.lower()}"
        setattr(WindowManager, attr, PointerProperty(type=cls))
        _FMT[key] = {
            "idname": idname, "cls": cls, "attr": attr, "props": order,
            "propset": set(order), "flags": flags, "arrays": arrays, "no_preset": no_preset,
        }
    except Exception:
        traceback.print_exc()


def _group(wm, key):
    meta = _FMT.get(key)
    return getattr(wm, meta["attr"], None) if meta else None


def _kwargs_for(wm, key):
    """Current option values for a format, as keyword arguments for its native operator."""
    meta, grp = _FMT.get(key), _group(wm, key)
    if meta is None or grp is None:
        return {}
    kwargs = {}
    for pid in meta["props"]:
        val = getattr(grp, pid)
        if pid in meta["flags"]:
            val = set(val)
        elif pid in meta["arrays"]:
            val = tuple(val)
        kwargs[pid] = val
    return kwargs


# ---------------------------------------------------------------------------
# Presets (shared with the native dialogs: presets/operator/<idname>/*.py)
# ---------------------------------------------------------------------------
def _preset_subdir(idname):
    return os.path.join("operator", idname)


def _user_preset_dir(idname, create=False):
    return bpy.utils.user_resource(
        "SCRIPTS", path=os.path.join("presets", _preset_subdir(idname)), create=create
    )


def _preset_files(idname):
    """name -> path for every preset of a native importer; user presets win."""
    found = {}
    for folder in reversed(bpy.utils.preset_paths(_preset_subdir(idname))):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for fn in names:
            if fn.lower().endswith(".py"):
                found[os.path.splitext(fn)[0]] = os.path.join(folder, fn)
    return found


def _parse_preset(path):
    """Read `op.<prop> = <literal>` lines from a preset file without executing it."""
    values = {}
    with open(path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    for node in tree.body:
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1):
            continue
        target = node.targets[0]
        if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
                and target.value.id == "op"):
            try:
                values[target.attr] = ast.literal_eval(node.value)
            except (ValueError, SyntaxError):
                pass
    return values


def _format_value(val):
    if isinstance(val, (set, frozenset)):
        return repr(set(val)) if val else "set()"
    if hasattr(val, "__len__") and not isinstance(val, str):
        return repr(tuple(val))
    return repr(val)


def _preset_text(values):
    lines = ["import bpy", "op = bpy.context.active_operator", ""]
    lines += [f"op.{pid} = {_format_value(val)}" for pid, val in values.items()]
    return "\n".join(lines) + "\n"


def _label_for(name):
    return bpy.path.display_name(name, has_ext=False, title_case=False)


class UNIVERSALIMPORT_OT_preset_apply(Operator):
    """Apply an import preset to the options shown below"""

    bl_idname = "universal_import.preset_apply"
    bl_label = "Apply Import Preset"
    bl_options = {"INTERNAL"}

    key: StringProperty()
    filepath: StringProperty(subtype="FILE_PATH")

    def execute(self, context):
        meta, grp = _FMT.get(self.key), _group(context.window_manager, self.key)
        if meta is None or grp is None:
            return {"CANCELLED"}
        try:
            values = _parse_preset(self.filepath)
        except (OSError, SyntaxError) as exc:
            self.report({"ERROR"}, f"Could not read preset: {exc}")
            return {"CANCELLED"}
        applied = 0
        for pid, val in values.items():
            if pid not in meta["propset"]:
                continue
            try:
                setattr(grp, pid, set(val) if pid in meta["flags"] else val)
                applied += 1
            except (TypeError, ValueError, AttributeError):
                pass
        if context.area:
            context.area.tag_redraw()
        self.report({"INFO"}, f"Applied {applied} setting(s)")
        return {"FINISHED"}


class UNIVERSALIMPORT_OT_preset_save(Operator):
    """Save the current options as a preset (also usable in the native import dialog)"""

    bl_idname = "universal_import.preset_save"
    bl_label = "Save Import Preset"
    bl_options = {"INTERNAL"}

    key: StringProperty()
    preset_name: StringProperty(name="Name")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        meta, grp = _FMT.get(self.key), _group(context.window_manager, self.key)
        filename = bpy.path.clean_name(self.preset_name.strip())
        if meta is None or grp is None or not filename:
            return {"CANCELLED"}
        values = {
            pid: val for pid, val in _kwargs_for(context.window_manager, self.key).items()
            if pid not in meta["no_preset"]
        }
        folder = _user_preset_dir(meta["idname"], create=True)
        with open(os.path.join(folder, filename + ".py"), "w", encoding="utf-8") as f:
            f.write(_preset_text(values))
        if context.area:
            context.area.tag_redraw()
        self.report({"INFO"}, f"Saved preset '{self.preset_name.strip()}'")
        return {"FINISHED"}


class UNIVERSALIMPORT_OT_preset_remove(Operator):
    """Delete one of your saved presets"""

    bl_idname = "universal_import.preset_remove"
    bl_label = "Remove Import Preset"
    bl_options = {"INTERNAL"}

    key: StringProperty()
    filepath: StringProperty(subtype="FILE_PATH")

    def execute(self, context):
        meta = _FMT.get(self.key)
        if meta is None:
            return {"CANCELLED"}
        user_dir = os.path.realpath(_user_preset_dir(meta["idname"]))
        target = os.path.realpath(self.filepath)
        # Only ever delete .py files inside the user's own preset folder.
        if os.path.dirname(target) != user_dir or not target.lower().endswith(".py"):
            self.report({"ERROR"}, "Only your own presets can be removed")
            return {"CANCELLED"}
        try:
            os.remove(target)
        except OSError as exc:
            self.report({"ERROR"}, f"Could not remove preset: {exc}")
            return {"CANCELLED"}
        return {"FINISHED"}


class UNIVERSALIMPORT_MT_preset_remove(Menu):
    bl_label = "Remove Preset"

    def draw(self, context):
        key, layout = _STATE["key"], self.layout
        meta = _FMT.get(key)
        user_dir = _user_preset_dir(meta["idname"]) if meta else ""
        names = sorted(n for n in os.listdir(user_dir) if n.lower().endswith(".py")) if user_dir else []
        if not names:
            layout.label(text="No saved presets")
        for fn in names:
            op = layout.operator("universal_import.preset_remove",
                                 text=_label_for(os.path.splitext(fn)[0]))
            op.key, op.filepath = key, os.path.join(user_dir, fn)


class UNIVERSALIMPORT_MT_presets(Menu):
    bl_label = "Presets"

    def draw(self, context):
        key, layout = _STATE["key"], self.layout
        meta = _FMT.get(key)
        if meta is None:
            layout.label(text="Select a file first")
            return
        files = _preset_files(meta["idname"])
        for name, path in sorted(files.items(), key=lambda kv: kv[0].lower()):
            op = layout.operator("universal_import.preset_apply", text=_label_for(name))
            op.key, op.filepath = key, path
        if files:
            layout.separator()
        op = layout.operator("universal_import.preset_save", text="Save Preset...", icon="ADD")
        op.key = key
        layout.menu("UNIVERSALIMPORT_MT_preset_remove", icon="REMOVE")


# ---------------------------------------------------------------------------
# Main operator
# ---------------------------------------------------------------------------
class UNIVERSALIMPORT_OT_import(Operator, ImportHelper):
    """Import any supported file; the format is chosen by filtering in the browser"""

    bl_idname = "universal_import.file"
    bl_label = "Import (All Supported Formats)"
    bl_options = {"REGISTER", "UNDO"}

    # Multi-file selection
    files: CollectionProperty(type=OperatorFileListElement, options={"HIDDEN", "SKIP_SAVE"})
    directory: StringProperty(subtype="DIR_PATH", options={"HIDDEN", "SKIP_SAVE"})

    filter_glob: StringProperty(default="", options={"HIDDEN"})
    format_filter: EnumProperty(
        name="Format Filter",
        description="Limit the file browser to one format",
        items=_filter_items,
        update=_update_filter,
    )

    def invoke(self, context, event):
        _refresh()
        for key in _RESOLVED:
            _ensure_format(key)
        self.filter_glob = _glob_for(list(_RESOLVED))
        return super().invoke(context, event)

    def _current_key(self, context):
        """Which format's options to show: the chosen filter, else the highlighted file."""
        if self.format_filter != "ALL":
            return self.format_filter if self.format_filter in _FMT else None
        params = getattr(context.space_data, "params", None)
        name = getattr(params, "filename", "") if params else ""
        ext = os.path.splitext(name or self.filepath)[1].lower()
        key = EXT_TO_KEY.get(ext)
        return key if key in _FMT else None

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(self, "format_filter")

        key = self._current_key(context)
        _STATE["key"] = key
        if key is None:
            layout.label(text="Select a file to see its import options")
            return
        grp = _group(context.window_manager, key)
        if grp is None:
            return

        layout.menu("UNIVERSALIMPORT_MT_presets", text="Presets", icon="PRESET")
        layout.separator()
        for pid in _FMT[key]["props"]:
            layout.prop(grp, pid)

    def execute(self, context):
        paths = [os.path.join(self.directory, f.name) for f in self.files if f.name]
        if not paths and self.filepath:
            paths = [self.filepath]

        imported, failed = 0, []
        for path in paths:
            ext = os.path.splitext(path)[1].lower()
            key = EXT_TO_KEY.get(ext)
            base = os.path.basename(path)
            if key is None:
                failed.append(f"{base}: unsupported type")
                continue
            idname = _RESOLVED.get(key)
            op = _get_op(idname) if idname else None
            if op is None:
                failed.append(f"{base}: importer not available")
                continue
            try:
                result = op(filepath=path, **_kwargs_for(context.window_manager, key))
            except Exception as exc:  # native importers raise on bad files or bad options
                failed.append(f"{base}: {exc}")
                continue
            if "FINISHED" in result:
                imported += 1
            else:
                failed.append(f"{base}: importer cancelled")

        for msg in failed:
            self.report({"WARNING"}, msg)
        if imported:
            self.report({"INFO"}, f"Imported {imported} file(s)")
            return {"FINISHED"}
        return {"CANCELLED"}


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------
_CLASSES = (
    UNIVERSALIMPORT_OT_preset_apply,
    UNIVERSALIMPORT_OT_preset_save,
    UNIVERSALIMPORT_OT_preset_remove,
    UNIVERSALIMPORT_MT_preset_remove,
    UNIVERSALIMPORT_MT_presets,
    UNIVERSALIMPORT_OT_import,
)


def _menu_func(self, context):
    self.layout.operator(
        UNIVERSALIMPORT_OT_import.bl_idname, text="All Supported Formats...", icon="IMPORT"
    )
    self.layout.separator()


def register():
    _refresh()
    for cls in _CLASSES:
        bpy.utils.register_class(cls)
    for key in list(_RESOLVED):
        _ensure_format(key)
    bpy.types.TOPBAR_MT_file_import.prepend(_menu_func)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(_menu_func)
    for key in list(_FMT):
        _drop_format(key)
    for cls in reversed(_CLASSES):
        bpy.utils.unregister_class(cls)
    _RESOLVED.clear()
