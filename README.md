# Seiji Tools for Blender

Eight small workflow tools for Blender in one install: importing, isolating, finding things in the Outliner, working from the 3D cursor, sliding vertices, rendering and managing cameras.

Each tool can be switched off on its own, and every shortcut can be changed, in **Edit > Preferences > Add-ons > Seiji Tools**.

## Tools and shortcuts

| Tool | Shortcut | What it does |
|---|---|---|
| [Universal Import](#universal-import) | none, **File > Import > All Supported Formats...** | One file browser for every format, with the format filter inside it |
| [Isolate Levels](#isolate-levels) | `Shift+I` | Isolate the selection in nested levels; with nothing selected, step back out |
| | `Shift+Alt+I` | Leave every isolation level at once |
| [Outliner Focus](#outliner-focus) | `Shift+F` (mouse over the Outliner) | Show only selected objects; the Outliner also follows the active object |
| [Cursor Scale](#cursor-scale) | `Ctrl+Alt+S` | Scale the selection from the 3D cursor |
| [Cursor Aim](#cursor-aim) | `Shift+Right Click`, drag to aim | Place the 3D cursor on a surface and aim its Y axis |
| [Slide to Vertex](#slide-to-vertex) | `Shift+Alt+V` (mesh Edit Mode) | Slide one selected vertex straight toward another |
| [Render Panel](#render-panel) | `Ctrl+Shift+F12`, or sidebar (`N`) > **Render** | Render settings, quality presets and auto-named saves in one panel |
| [Camera List](#camera-list) | `Shift+Alt+C`, or sidebar (`N`) > **Cameras** | Every camera in one list to select, look through or set for rendering |

Two shortcuts replace Blender defaults over the 3D viewport:

- `Ctrl+Alt+S` is normally **Save Incremental**, which is still in the **File** menu.
- `Shift+Right Click` and drag normally slides the 3D cursor around.

## Install

Requires **Blender 5.3 or newer**.

> **Already using the standalone Universal Import extension?** Remove it first. It is included here, and the two clash if both are enabled.

1. Download `seiji_tools-<version>.zip` from the [latest release](../../releases/latest).
2. In Blender, open **Edit > Preferences > Get Extensions**, open the drop-down at the top right and choose **Install from Disk...**
3. Pick the zip and make sure **Seiji Tools** is enabled.

## The tools

### Universal Import

One **File > Import > All Supported Formats...** entry for every importable format.

- Limit the browser to one format with **Format Filter**, or show everything importable at once.
- The side panel shows the native importer's own options, read from your Blender at runtime.
- Presets are shared with Blender's own import dialogs, in both directions.
- Select several files at once; each goes to the native importer for its extension.

Formats: OBJ, FBX, glTF, USD, Alembic, STL, PLY, Collada, X3D/VRML, BVH, SVG and OpenVDB. Any format your Blender has no importer for is left out.

### Isolate Levels

Select objects and press the shortcut to hide everything else. Select fewer and press it again to go a level deeper. With nothing selected, it steps back out one level. Objects you had hidden yourself stay hidden. Lights stay visible by default, which can be changed in the preferences.

### Outliner Focus

When the active object changes, the Outliner opens the collections around it and scrolls to it. **Selected Only**, in the Outliner header, filters the list to the selection and remembers the filter it replaced.

### Cursor Scale

Scales from the 3D cursor in Object Mode and mesh Edit Mode without changing your pivot point setting. It is Blender's normal scale from there: `X`/`Y`/`Z` to constrain, type a number, `Esc` to cancel.

### Cursor Aim

`Shift+Right Click` puts the cursor on the surface with Z along the normal. Keep holding and drag to aim Y along the surface, then release. Hold `Ctrl` for 15° steps, or press `Esc` to put the cursor back.

Set the transform orientation to **Cursor** to move, rotate or scale along the axes you aimed.

### Slide to Vertex

Like vertex slide, but along the straight line between two vertices, with no edge or face needed between them. Select the target first, then the vertex to move, and press the shortcut.

- Type a number for an exact position: `0.5` is halfway.
- `Shift` for fine control, `Ctrl` for steps of 0.1.
- `F` slides the other vertex instead; `C` allows going past the ends.

Mirror modifier clipping is respected.

### Render Panel

- **Render Image** and **Animation** save to a `renders` folder beside the .blend, named by file, camera and number, and never overwrite an earlier render.
- **Draft / Preview / Final** set size, samples and noise threshold together. Use the arrow beside them to store your own values.
- Camera, size, quality, look, frame range and output settings are Blender's own, so they stay in step with the Properties editor.

`F12` is unchanged and still renders without saving.

### Camera List

Click a name to select the camera, double-click to rename it. The first button looks through the camera without changing which one renders; the second makes it the render camera. Cameras are sorted by name, and hidden ones are greyed out.

## Building from source

The extension lives in [`seiji_tools/`](seiji_tools). Each tool is one module in [`seiji_tools/tools/`](seiji_tools/tools), listed in `TOOLS` in [`seiji_tools/__init__.py`](seiji_tools/__init__.py).

```
blender --command extension validate seiji_tools
blender --command extension build --source-dir seiji_tools --output-dir dist
```

`dist/` is git-ignored. Attach the zip to a GitHub Release rather than committing it.

## History

This repository started as the standalone [Universal Import 0.2.0](../../tree/v0.2.0) extension, which is now one of the tools in Seiji Tools.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
