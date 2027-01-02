# Seiji Tools for Blender

Nineteen small workflow tools for Blender in one install: importing, isolating, finding things in the Outliner, working from the 3D cursor, sliding vertices, rendering with a queue, cameras with composition guides and lens distortion, animation, and marking up a model for review.

Each tool can be switched off on its own, and every shortcut can be changed, in **Edit > Preferences > Add-ons > Seiji Tools**.

## Tools and shortcuts

| Tool | Shortcut | What it does |
|---|---|---|
| [Universal Import](#universal-import) | none, **File > Import > All Supported Formats...** | One file browser for every format, with the format filter inside it |
| [Isolate Levels](#isolate-levels) | `Shift+I` | Isolate the selection in nested levels; with nothing selected, step back out |
| | `Shift+Alt+I` | Leave every isolation level at once |
| [Outliner Focus](#outliner-focus) | `Shift+F` (mouse over the Outliner) | Show only selected objects; the Outliner also follows the active object |
| [Outliner Type Solo](#outliner-type-solo) | funnel button in the Outliner header | Show only lights, only empties, or another kind of object |
| [Cursor Scale](#cursor-scale) | `Shift+Alt+S` | Scale the selection from the 3D cursor |
| [Cursor Move](#cursor-move) | `Shift+Alt+G` | Move the selection from the 3D cursor, along its own axes |
| [Cursor Rotate](#cursor-rotate) | `Shift+Alt+R` | Rotate the selection around the 3D cursor, on the cursor's own axes |
| [Cursor Aim](#cursor-aim) | `Shift+Right Click`, drag to aim | Place the 3D cursor on a surface and aim its Y axis |
| [Slide to Vertex](#slide-to-vertex) | `Shift+Alt+V` (mesh Edit Mode) | Slide one selected vertex straight toward another |
| [Render Panel](#render-panel) | `Ctrl+Shift+F12`, or sidebar (`N`) > **Render** | Render settings, quality presets and auto-named saves in one panel |
| [Render Queue](#render-queue) | **Queue** buttons in the Render and Cameras panels | Render a list of shots one after another in the background, even with Blender closed |
| [Camera List](#camera-list) | `Shift+Alt+C`, or sidebar (`N`) > **Cameras** | Every camera in one list to select, look through or set for rendering, with [composition guides](#composition) and [lens distortion](#lens-distortion) |
| [Offset Animation](#offset-animation) | `Shift+Alt+O`, or the button after Proportional Editing | Move an object together with its whole animation |
| [Graph Window](#graph-window) | `Shift+Alt+F`, or the button in the Outliner header | Curves of the selected objects in their own Graph Editor window |
| [Graph Easing](#graph-easing) | `Alt+E` (Graph Editor), or its sidebar (`N`) > **Easing** | Set how strongly keyframes ease, as a percentage, per side |
| [Graph Infinity](#graph-infinity) | Graph Editor sidebar (`N`) > **Easing** | Hold, continue or loop curves before and after their keys |
| [Graph Track Select](#graph-track-select) | click a track in the Graph Editor | Also selects that track's keyframes |
| [Material Window](#material-window) | button in the material's **Surface** panel | The material's nodes in their own Shader Editor window |
| [Review Markup](#review-markup) | `Shift+Alt+M`, or sidebar (`N`) > **Review** | Draw feedback on the model or over the view, add notes, submit it as a round |
| [Review Send](#review-send) | sidebar (`N`) > **Review** > **Send to Claude** | Hand a submitted round straight to a Claude Code session kept per asset |

Three shortcuts replace Blender defaults over the 3D viewport:

- `Shift+Alt+S` is **To Sphere** in mesh Edit Mode, which is still in **Mesh > Transform**.
- `Shift+Alt+G` is **Remove Selected from Active Collection** in Object Mode, which is still in **Object > Collection**.
- `Shift+Right Click` and drag normally slides the 3D cursor around.

## Install

Requires **Blender 5.3 or newer**.

> **Already using the standalone Universal Import extension?** Remove it first. It is included here, and the two clash if both are enabled.

1. Download `seiji_tools-<version>.zip` from the [latest release](../../releases/latest).
2. In Blender, open **Edit > Preferences > Get Extensions**, open the drop-down at the top right and choose **Install from Disk...**
3. Pick the zip and make sure **Seiji Tools** is enabled.

### Updating

From 1.37.0 on, open **Edit > Preferences > Add-ons > Seiji Tools** and press **Check for Updates**. If there is a newer release, **Install** downloads it and installs it over the current one. Shortcuts and settings are kept, and nothing is looked up until you press the button. Blender has to be allowed online: **Preferences > System > Allow Online Access**.

Older versions have no button: install the newest zip once as above.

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

### Outliner Type Solo

The funnel button in the Outliner header opens a **Show Only** list: Meshes, Armatures, Lights, Empties, Cameras, Grease Pencil and Others.

- Click a kind to show only that one. Click it again to get back what was shown before.
- `Shift` and click adds a kind to what is shown, or takes it out.
- The button is filled in while any kind is hidden.

It sets the same checkboxes as the Outliner's own filter popover, so both stay in step.

### Cursor Scale

Scales from the 3D cursor in Object Mode and mesh Edit Mode without changing your pivot point setting. It is Blender's normal scale from there: `X`/`Y`/`Z` to constrain, type a number, `Esc` to cancel.

### Cursor Move

Moves from the 3D cursor in Object Mode and mesh Edit Mode, whatever your orientation and pivot point are set to.

- `X`, `Y` and `Z` move along the cursor's own axes; press the same key again for the global axis. Aim the cursor at a surface with [Cursor Aim](#cursor-aim) and `Z` moves straight in or out of it.
- When you snap, the point under the cursor is what lands on the target. Put the cursor on the corner you want to carry the object by.

### Cursor Rotate

Rotates around the 3D cursor in Object Mode and mesh Edit Mode, whatever your pivot point is set to. `X`, `Y` and `Z` use the cursor's own axes; press the same key again for the global axis. Pairs well with [Cursor Aim](#cursor-aim).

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

- The **Denoiser** dropdown under Quality switches between OpenImageDenoise and OptiX (Cycles).

`F12` is unchanged and still renders without saving.

### Render Queue

**Queue Image** and **Queue Animation** add the shot to a separate window that renders a list of shots one after another. It keeps going when Blender is closed, and nothing renders until you press **Start**.

- Each shot is a snapshot of your file, unsaved changes included, so you can keep working. Linked files are not part of it.
- Change the order, frame range, resolution, samples, noise threshold or denoiser of a shot before it starts, or pick a Draft / Preview / Final preset.
- **Pause** freezes the render, **Stop** frees the graphics card. An image sequence continues from its last finished frame, also after a crash. A video starts over.
- **MP4 preview when done** makes an MP4 of the frames beside their folder when a shot finishes. It is a toggle on every animation, and finished shots have a **Make MP4** button.
- **Queue Shots** adds every camera that is [starred as a shot](#camera-list), each with its own frame range.
- Shots fold down to one line.
- **Update and Render** takes a new snapshot from the .blend as it is saved now and keeps the shot's camera, frames and quality. **Render Again** repeats the old one.
- **Add Files** queues other .blend files without opening them. Files that depend on Python drivers are better queued from inside Blender, where you have allowed them to run.

It is a small local program that runs on the Python that comes with Blender. Its page is only reachable from the same computer, and it quits by itself when it has nothing to do. The list and snapshots are kept in `%LOCALAPPDATA%\Seiji Render Queue` on Windows, `~/Library/Application Support/Seiji Render Queue` on macOS and `~/.local/share/Seiji Render Queue` on Linux. So far it has only been tested on Windows.

### Camera List

Click a name to select the camera, double-click to rename it. The first button looks through the camera without changing which one renders; the second makes it the render camera. Cameras are sorted by name, and hidden ones are greyed out.

- The **star** marks a camera as a shot, apart from cameras that were only made to try something. **Queue Shots** adds all starred ones to the [render queue](#render-queue).
- **Store Range** keeps the timeline's frame range on the highlighted camera. The timeline is set to it whenever that camera becomes the render camera, and the Render panel and the queue always use it, unless **Manual Range** is on in the Render panel.
- **Make Local** ties this viewport to the highlighted camera, whichever camera renders. Click again to follow the render camera.
- **Camera from View** makes a new camera framed like the viewport, or copies the camera you are looking through.
- **Lock Camera to View** makes navigating the viewport move the camera.
- **Limit Render to Frame** makes Rendered view skip everything outside the camera frame. Final renders are not affected.

#### Composition

A fold-out section with guides over the camera frame: thirds, golden ratio, center, diagonals, golden spiral, a grid of your own and safe areas. **Crop** shows how 2.39, 1.85, 16:9, 1:1, 4:5, 9:16 or any other ratio would frame the shot, and the guides follow it.

They work with every camera, also linked ones, can be hidden per viewport and never appear in renders.

#### Lens Distortion

A fold-out section in the Cameras panel. **Add to** *camera* sets up the compositor for you, and every camera keeps its own settings.

- Presets, plus **Distortion** and **Color Fringing** sliders that can be keyframed. **Fill Frame** zooms in slightly so a bulge leaves no black corners.
- Renders follow whichever camera is rendering, and look the same on computers without Seiji Tools.
- **Show in Viewport** works in Solid and Wireframe view too, where Blender's compositor does not run.

While it shows in Solid or Wireframe view, gizmos and on-screen text are hidden inside the camera frame, and clicks land where objects really are rather than where they appear. Material Preview and Rendered view use the render camera's lens, even when you look through another camera.

### Offset Animation

Moves an animated object together with its whole animation, for example to reframe a camera and keep its dolly.

- Turn on the button after Proportional Editing, and every way of moving an object counts: `G`, `R`, `S`, gizmos, and navigating with **Lock Camera to View**.
- `Shift+Alt+O` does the same for a single move.
- Works in Object Mode on location, rotation and scale keys. No keys are added: Auto Keying is off meanwhile and comes back afterwards.

NLA strips, bones and animation linked from another file are not supported.

### Graph Window

Opens a Graph Editor window for the selected objects and fits their curves to it. Click again to load another selection into the same window. Also in the Outliner's right-click menu.

### Graph Easing

`100 %` is Blender's default handle length, `0 %` is no easing, and up to `300 %` reaches the next key.

- Sliders and buttons for both handles, or only the one before or after the key.
- **Handle Angle** decides what changing the easing does to the angle: **Keep** leaves it alone, **Flat** makes the handles horizontal. **Flatten Now** flattens without changing the percentage.
- `Alt+E` and drag to set it at the mouse: `A` before, `D` after, `S` both, `F` flatten, `Shift` fine, `Ctrl` for 10 % steps, or type a number.
- **Reset to Automatic** returns to Blender's automatic handles.

### Graph Infinity

Two menus, **Before** the first key and **After** the last one, for the selected curves or all in view:

| Option | What the curve does |
|---|---|
| **Hold** | Stays at the value of the end key |
| **Continue** | Keeps going at the speed it has there. A curve that eases to a stop has nothing to continue |
| **Loop** | Repeats. Smooth when the first and last value are the same |
| **Loop with Offset** | Repeats, each time from where the last one ended |
| **Ping-Pong** | Repeats, every other time backwards |

It is saved as Blender's own curve settings, so files work without Seiji Tools.

### Graph Track Select

Clicking a track in the Graph Editor's list also selects its keyframes, so `Numpad .` frames them and any key tool works right away. A group header selects the keys of every track in it.

### Material Window

**Open in Shader Editor**, at the top of a material's Surface panel, opens its nodes in their own window. The window follows the active object and its selected material.

### Review Markup

Draw feedback straight onto the model, or flat over the view like on a screenshot, and hand it over as a review round. Start it with `Shift+Alt+M`; `Enter`, `Esc` or the shortcut again stops it.

- `1` to `6` pick Freehand, Line, Polyline, Arrow, Box and Circle. `Shift` gives 45° lines and arrows, square boxes, true circles, and a straight piece inside a freehand stroke.
- `Tab` switches between **Paint Over** and **Surface**. Surface strokes stick to the model and show from anywhere. Paint-over strokes belong to the view they were drawn in, and that view is stored so the panel can take you back to it.
- `R`, `G`, `Y` and `B` set the meaning: Remove, Add, Change or Question.
- Strokes drawn one after another are one markup with one number. `N` types its note, `Space` starts the next markup.
- Click a markup's number to select it: the others are dimmed and new strokes join it. `H` hides the notes of the other markups.
- `E` is an eraser for the strokes of the selected markup. `Ctrl+Z` takes the last stroke back.

**Submit Round** closes the set of markups and writes it, with a screen capture per view, to a `review` folder beside the .blend. Every stroke records which objects are under it and, for closed shapes, inside it. **Clear Earlier Rounds** removes submitted rounds again.

### Review Send

Sends a submitted round to [Claude Code](https://docs.claude.com/en/docs/claude-code/overview), which works on the open file through Blender's MCP add-on, marks each markup done or not done, and replies in the panel.

- **Send To** is a name such as the asset's. Every name is one long-running session that keeps what it learned about that asset, and any .blend can send to any name.
- **Model** and **Effort** are chosen per round.
- With **Send When Submitting** on, the Submit Round button also sends the round.
- **Edit Brief** opens the standing notes the session is given with every round: the rules for acting on a round, and what to know about the asset.
- **Open in Claude Desktop** opens the session as a chat in the Claude desktop app.
- **Check Setup** says what is missing.

It needs Claude Code installed and signed in, and Blender's MCP add-on running. The session may only use Blender's tools and read files, but inside Blender it acts without asking. Sessions, briefs and replies are kept in `~/.seiji_tools/review/`. So far it has only been tested on Windows.

## Building from source

The extension lives in [`seiji_tools/`](seiji_tools). Each tool is one module in [`seiji_tools/tools/`](seiji_tools/tools), listed in `TOOLS` in [`seiji_tools/__init__.py`](seiji_tools/__init__.py). The render queue is in [`seiji_tools/queue_app/`](seiji_tools/queue_app).

```
blender --command extension validate seiji_tools
blender --command extension build --source-dir seiji_tools --output-dir dist
```

`dist/` is git-ignored. Attach the zip to a GitHub Release rather than committing it.

**Check for Updates** reads the latest release of this repository, so a release needs the tag `v<version>` and the built zip attached. The code is in [`seiji_tools/updater.py`](seiji_tools/updater.py).

## History

This repository started as the standalone [Universal Import 0.2.0](../../tree/v0.2.0) extension, which is now one of the tools in Seiji Tools.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
