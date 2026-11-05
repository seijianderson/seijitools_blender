# Universal Import for Blender

One **File > Import > All Supported Formats...** entry that opens a single file browser for every importable format. Choose a format from the filter dropdown (or leave it on *All*), select one or more files, adjust that format's own import options in the side panel, and import.

## Features

- **One entry, one browser.** A *Format Filter* dropdown limits the browser to a single format, or shows everything importable at once.
- **The native importer's real options.** The add-on reads each native importer's property list at runtime and mirrors it into the side panel, so the options always match the Blender version you are running.
- **Presets shared with Blender's own dialogs.** Presets use the same files as the native import dialogs (`presets/operator/<importer id>/`), so a preset saved here shows up there, and the other way around.
- **Multi-file import.** Each selected file is handed to Blender's native importer for its extension.
- **Adapts to your install.** A format whose native importer is missing in your Blender (for example, a bundled add-on that is disabled) is left out automatically.

## Supported formats

| Format | Extensions |
|---|---|
| Wavefront OBJ | `.obj` |
| FBX | `.fbx` |
| glTF 2.0 | `.glb` `.gltf` |
| Universal Scene Description | `.usd` `.usda` `.usdc` `.usdz` |
| Alembic | `.abc` |
| STL | `.stl` |
| Stanford PLY | `.ply` |
| Collada | `.dae` |
| X3D / VRML | `.x3d` `.wrl` |
| Motion capture (BVH) | `.bvh` |
| Scalable Vector Graphics | `.svg` |
| OpenVDB | `.vdb` |

Which of these appear depends on the importers present in your Blender version.

## Requirements

Blender 4.2 or newer (this is a Blender extension).

## Install

1. Download `universal_import-<version>.zip` from the [latest release](../../releases/latest).
2. In Blender, open **Edit > Preferences > Get Extensions**, open the drop-down at the top right, and choose **Install from Disk...**.
3. Pick the downloaded zip and make sure the extension is enabled.

## Usage

1. Choose **File > Import > All Supported Formats...**
2. Pick a **Format Filter**, or leave it on *All Supported Formats*. With *All*, the side panel shows the options for the format of the file you highlight.
3. Select one or more files.
4. Adjust the import options in the side panel. Use the **Presets** menu to apply, save, or remove presets.
5. Click **Import**.

## Building from source

The extension lives in [`universal_import/`](universal_import). To build an installable zip with Blender's own tooling:

```
blender --command extension validate universal_import
blender --command extension build --source-dir universal_import --output-dir dist
```

The zip is written to `dist/`, which is git-ignored. Attach it to a GitHub Release rather than committing it.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
