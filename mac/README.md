# Video Edit Desk for Mac (local prototype)

[Track the Mac workflow](https://github.com/Ishikawa-Hidekazu/video-edit-desk/issues/3) · [Stable command-line guide](../README.md)

| Task | v0.2.0 | Mac preview after setup |
| --- | --- | --- |
| Try the editor | Run a demo command and open a local URL | Open the app and choose **Open Demo** |
| Start an edit | Specify a source and workspace in Terminal | Choose a folder and check clip count and free space |
| Resume a shoot | Find the workspace and run its reopen command | Select the shoot in **Projects** |
| Select the same folder again | Manage workspace paths manually | Open the existing edit or explicitly choose **Create Separate Edit** |

## Build locally

Build from the repository root on a Mac with Swift 5.7+ and the macOS SDK. The app uses Python 3.10+ in /opt/homebrew/bin or /usr/local/bin and the same FFmpeg, ffprobe and font requirements as the editor. The local build targets the build Mac. Dependencies are not included. This is not a notarized release or an installer.

```sh
out="$(mktemp -d)"
python3 -B mac/build.py "$out"
```

The build creates a new Video Edit Desk.app in the output directory and verifies its ad hoc signature. It never installs or replaces an existing app. Use synthetic clips for evaluation. Do not bypass macOS security prompts.

## First edit

1. Open the local build and select **English** or **日本語**. The app remembers your choice across launches. Changing the editor language updates the native menu and toolbar too.
2. Select **Open Demo**. The first run creates three silent color clips. Replace a caption, save and preview. Return to **Projects** and select **Open Demo** again to resume your changes. The demo uses its own workspace, separate from the projects list.
3. For a new project, select **Choose Folder**. Select a trusted local folder containing top-level MOV, MP4 or M4V files, not a project library. Review the count and space available, then import. The app reads the originals in place. Previews, posters, plans, history and exports live under the current user’s Application Support/Video Edit Desk/Projects. The minimum free space check is not a prediction of disk usage. Keep the source connected. Wait for import to finish; processing cannot be cancelled during ingest.

Save in the editor before leaving. Open a saved project from **Projects**. Choosing the same folder again offers to open an existing edit or explicitly create a separate one. Separate edits need their own disk space. The app does not import legacy plans or automatically add new clips to an existing edit. **Workspace** opens the active work folder. **Connection** displays the current project and a temporary local address; never share it or send your plans or media to external services. Returning to Projects or quitting stops the listener.

## Headless verification

From the repository root, with the same output directory:

```sh
python3 -B -m unittest discover -s tests -p test_mac_host.py
swiftc mac/Worker.swift tests/MacPipe.swift -o "$out/MacPipe"
PYTHONPATH=tests python3 -B -c 'import sys, unittest, test_mac_host as t; t.WORKER=sys.argv[1:]; unittest.main(module=t, argv=["tests"])' "$out/MacPipe" "$out/Video Edit Desk.app/Contents/Resources"
```

The second run uses the actual Swift worker and bundled backend. To exercise the embedded editor in a hidden window with temporary preferences and a disposable demo library, run the following on a Mac with a graphical session.

```sh
swiftc mac/Desktop.swift mac/Worker.swift tests/MacWindow.swift -o "$out/MacWindow"
"$out/MacWindow" "$out/Video Edit Desk.app/Contents/Resources"
```

The window test checks the language change, subtitle persistence, preview duration, seeking and reopening. Separately test the native picker, scrolling, language selection, playback, typing, unsaved-close prompt, quit, relaunch, and removable-volume access in a disposable Mac user account before release.
