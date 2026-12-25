# Video Edit Desk

English | [日本語](README.ja.md)

Cut clips, review captions and export an MP4 on your Mac. Try the demo without footage, an account or an AI service.

Select **English** in the menu next to **Video Edit Desk**. The editor starts in Japanese. You can switch at any time without losing unsaved changes or moving the playhead. Your filenames and captions stay as written.

The browser remembers your choice at the same local address and port when site storage is available. If you restart the server on a different port, select your language again. The menu controls the editor only. See the [bilingual control guide](UI-LABELS.md).

## Watch a five-second edit come together

[![Watch the Niijima walkthrough showing two seaside clips in Video Edit Desk](https://taupe.site/wp-content/uploads/2026/12/video-edit-desk-niijima-poster.png)](https://taupe.site/wp-content/uploads/2026/12/video-edit-desk-niijima.mp4)

[Watch the 50-second walkthrough](https://taupe.site/wp-content/uploads/2026/12/video-edit-desk-niijima.mp4) · [English subtitles (WebVTT)](docs/niijima.en.vtt)

Trim a wave breaking against a seawall, revise a caption on the ferry home, then preview and export both shots as one MP4. The silent video shows the Japanese interface in v0.2.0. To use the English subtitles, save the video and the raw subtitle file and open them together in a compatible player.

The Niijima footage is separate from the download. The hands-on demo below creates its own clips.

## Try a three-second edit

You’ll need a Mac with Python 3.10 or later, FFmpeg with libx264, AAC and drawtext, ffprobe, the Hiragino Kaku Gothic W6 font, a browser that plays H.264 video and at least 1 GiB of free space. The download contains source code. You don’t need additional Python packages or browser extensions.

Open Terminal in the folder containing `desk.py` and run the demo.

```sh
python3 desk.py --demo
```

The demo checks your setup and creates three silent clips in a temporary folder. Keep Terminal open and open the local address it prints in a browser on the same Mac.

1. **Review the captions.** In the sidebar, select `B.mp4` (blue) and click **Approve**. Select `A.mp4` (red) and replace its caption with `Morning light`. Editing the text clears the review flag.
2. **Save your edit.** When the pending count reaches zero, click **Save**. The revision number should change to 2.
3. **Preview the cut.** Click **Preview edit**. You should see blue for 1.5 seconds, then red for 1.5 seconds. Green stays out of the edit. Use the cut menu to jump between clips, then close the preview.
4. **Export the video.** Click **Export MP4**. Look for `exports/rev-2.mp4` in the workspace printed in Terminal. For 1080p, choose 1920 × 1080, preview again and export. The editor saves `exports/rev-2-1080p.mp4` separately and keeps existing exports.
5. **Try restoring a revision.** In **History**, choose **Revision 1**, select **Restore** and confirm. Revision 3 brings back the original pending captions. Restore revision 2 to recover your edit. Your exported files stay intact.

To undo an unsaved change, use Undo. To stop the editor, wait for rendering to finish and press Ctrl+C in Terminal. Save a copy of any exports you want to keep outside the temporary folder. macOS may clear it.

To resume, run the printed **Reopen** command from the same source directory. Running `--demo` again creates a new project.

### If it doesn't start

Run `python3 --version` and `python3 desk.py --check`. The latter checks dependencies and subtitle settings without creating a project or starting the server. Check that both FFmpeg tools are on PATH. If drawtext is missing, put a compatible build first on PATH. For rendering, the editor prefers an existing `opt/ffmpeg-full/bin/ffmpeg` under the same prefix as the FFmpeg on PATH. It does not install anything. If playback fails, check H.264 support and use the current address, not an old port. See [reporting a problem](CONTRIBUTING.md), including when the editor never opens.

## Work with your own clips

Use copies of trusted files, a **separate empty workspace** outside the application directory and enough free space for proxies and exports. Never use the source folder as the workspace or nest one inside the other. Replace the example paths:

```sh
python3 ingest.py "/path/to/clips" "/path/to/workspace"
python3 desk.py --work "/path/to/workspace"
```

Ingest scans the top level for MOV, MP4 and M4V files and builds posters, 540p proxies and a local index. Do not move or replace source files while editing. If a source changes, stop the editor, re-ingest, and check timings again. Preview and export render from the original sources.

If the source drive disconnects, the proxy may still play. Reconnect the drive at its original location, check the source files and retry. Do not re-ingest an empty folder over the project. For a missing workspace drive, reconnect it and restart with the original `--work` path.

See the [control guide](UI-LABELS.md) for the buttons used below.

- **Trim a clip.** Add a range and set its start and end in seconds. The end point is exclusive. You can mute a range.
- **Add captions.** Each caption lasts until the next caption, the end of the range or two seconds, whichever comes first. Use up to two lines of 24 characters each.
- **Arrange clips.** Move clips earlier or later, or exclude one without deleting its edits. The output numbers show the playback order. Clips without ranges stay out of the video.
- **Review and render.** Save before rendering. You can preview pending captions. To export, resolve all pending captions, including those on excluded clips.
- **Cancel a render.** The cancel button affects only the active render started on this page. Wait for confirmation before retrying the same revision. If the file was already saved, keep it. Closing the tab or losing the connection leaves the render running. Check the export folder before retrying. The editor cannot recover unfinished files after a forced shutdown.

## Limits and privacy

- 960×540 or 1920×1080 at 30 fps, H.264. Maximum **64 ranges and 600 seconds combined** (18,000 frames). Each endpoint rounds to the nearest frame. The progress display shows sources checked or video time rendered, not a countdown. Playback begins after the full render.
- Source checks through output verification have a 180-second processing budget for up to 32 ranges and 180 seconds of footage. Larger projects have a 240-second budget. Dense footage and late trims can exceed this even below the duration limit. Split the project if needed.
- Up to four inputs at a time. Allow space for up to 2 GiB of intermediate parts plus the final movie, with 512 MiB of disk headroom. Previews share a 1 GiB pool of up to four videos per server. Close unused previews. Unclaimed previews expire after 30 seconds, otherwise after ten minutes without access.
- One video track and zero or one mono/stereo audio track per clip. Audio becomes stereo AAC at 48 kHz. Missing or muted sections are silent. A project with no audio tracks exports video only. Extra video, cover images, multiple audio tracks, subtitle streams and unknown tracks are rejected. Music beds, transitions and unsupported plan instructions block rendering.
- Camera data streams are accepted but not copied. Proxies, posters and rendered movies disable source tag and chapter copying, including location, recording time and timecode. New containers still have technical tags. This does not remove information visible in the image, captions or sound. Stop the editor and re-ingest older projects **on a copy** to rebuild older proxies and posters; opening an old workspace alone does not sanitize it or existing exports.
- Single trusted user, loopback only. Do not expose the port, use untrusted workspaces, or share the workspace, plans, history, local URLs or terminal output. They can reveal personal filenames, media and paths. No analytics, uploads or AI integrations are enabled.

This version finishes at **30 fps only**, not 59.94 fps. Work on copies. If the editor detects unsupported instructions, it warns and blocks preview and export rather than removing those instructions. Unknown items may not appear in the editing controls. Keep the original workflow for 59.94 fps delivery, custom effects, audio mixing and projects that require those instructions.

## Choose a caption font

The single-clip overlay uses the browser font. Check the full preview for the actual burned-in typeface, line breaks and position. By default this uses the Mac font listed above. To use a different local font, you need a readable non-symlink TTF, OTF or TTC file that you have permission to use, plus Fontconfig's `fc-scan` on PATH. Nothing is downloaded. Check that the font includes all characters in your captions.

```sh
python3 desk.py --check --font "/path/to/font.ttf"
python3 desk.py --demo --font "/path/to/font.ttf"
```

Replace the example with your own file. The font path is not saved in the plan or sent to the browser. Supply the same `--font` when reopening with `--work`; the demo's Reopen line uses a placeholder. Invalid selections stop the operation. Remove the option to deliberately return to the default. Font and style changes do not create a new revision or authorize replacing a previous export.

## Customize with a local assistant

No AI is needed. For a reversible styling change, ask an assistant: *Suggest JSON only for a 28 px caption with a 64 px bottom margin. Do not access my footage or project.* Inspect the result: `{"size":28,"bottom":64}`. Put it in a separate `subtitles.json` **outside** this source folder. Start with `python3 desk.py --demo --settings "/path/to/subtitles.json"`. Use size 20–36 and bottom 12–180 in 540p units. They double at 1080p. Omit the option to restore defaults.

An authorized local editor can read `GET /api/plan` and submit the complete edited object to `POST /api/plan` with the same `rev`. Preserve all other fields, including the exact [caption type](UI-LABELS.md#caption-data) in the project file. Mark proposed captions with `"by":"ai"` for manual review. Existing nonempty author markers still require review. On HTTP 409 reload the latest revision and reconcile changes; do not overwrite the file directly. Never send private plans to an external service.

## Verification

Run the tests from this folder. The camera fixture needs an FFmpeg build with `-display_rotation`. Node.js with the built-in test runner is only needed for the JavaScript tests. The optional long tests need 5 GiB free. Run **one at a time**.

```sh
python3 -m unittest discover -s tests
node --test tests/shortcuts.test.js
PYTHONPATH=. nice -n 12 python3 tests/measure_longform.py 540 both
PYTHONPATH=. nice -n 12 python3 tests/measure_longform.py 1080 both
```

The long tests use 64 synthetic files made from two flat colors with a silent track on one color. They compare the preview and export, inspect a cut boundary and check frame and sample counts. They do not measure real-world footage, ingest throughput or perceived audio quality.

## License

[MIT](LICENSE) for this source. Python, FFmpeg, codecs, fonts, browsers, AI models and media are not included. Use your own compatible dependencies and footage you have permission to edit.
