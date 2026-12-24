# Video Edit Desk

English | [日本語](README.ja.md)

A local video editor for macOS. Pick ranges, review Japanese captions, reorder clips and export an MP4. The interface is in Japanese. The demo needs no footage, account or AI service.

## Try a three-second edit

Use a trusted Mac with **Python 3.10+**, **FFmpeg** with libx264, AAC and drawtext, **ffprobe**, the macOS Hiragino Kaku Gothic W6 font and a modern browser with H.264 playback. Allow at least 1 GiB free for the demo. This is source code, not a packaged app. No Python packages, browser extensions or server accounts are required.

Open Terminal in the extracted folder containing `desk.py` and run:

```sh
python3 desk.py --demo
```

This checks dependencies, creates three silent color clips in a fresh temporary directory, and prints a **Reopen** command and a local address. Open that address on the same Mac. Keep Terminal open.

1. Under **確認待ち字幕** (pending captions), select blue B and click **承認** (approve). Select red A and change **字幕本文** (caption) from 朝の光 to 朝の窓. Editing a caption clears its pending flag. When the pending count reaches zero, click **保存** (save). Look for **版 2**.
2. Click **通し再生** (preview). Expect blue B, then red A at 1.50 seconds; green C is excluded. Use **カットから再生** to jump between cuts. Click **閉じる** to close.
3. Click **MP4出力** (export). **保存済み** means the file is saved under the printed workspace, normally `exports/rev-2.mp4`. For 1920×1080 select that size, check another preview, then export to `exports/rev-2-1080p.mp4`. Existing exports are never replaced.
4. To undo an unsaved edit, use **元に戻す**. For a saved edit, choose **版 1** in the history menu and click **復元** then **復元する**. This creates revision 3 with the original pending captions. Restore revision 2 to get your edit back. Exported files remain intact.
5. Stop with Ctrl+C after rendering finishes. Use the printed **Reopen** command in the same source directory to resume. Running `--demo` again starts a different project. Temporary directories may be cleared by macOS; keep wanted exports elsewhere.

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

- Use **範囲を追加** to add a range, **開始を設定** and **終了を設定** to trim, **消音** to mute and **字幕を追加** to add a caption. Times are in seconds. The end is exclusive. A caption lasts until the next caption, the end of the range or two seconds, whichever comes first. Use up to two lines of 24 characters each.
- **前へ** and **後へ** reorder clips. **除外** skips a clip without deleting its edits. The output numbers show the actual sequence. Clips without ranges do not appear. Preview allows pending captions; export requires all pending captions resolved, even on excluded clips.
- Save before rendering. **生成を中止** cancels only the active render started on this page. Wait for **停止完了**, then retry the same revision. If saving won the race, keep the saved file. Closing a tab or losing a connection does not cancel the render. Check the export folder before retrying. Forced server termination and recovery of abandoned intermediate files are not supported.

## Limits and privacy

- 960×540 or 1920×1080 at 30 fps, H.264. Maximum **64 ranges and 600 seconds combined** (18,000 frames). Each endpoint rounds to the nearest frame. The progress display shows sources checked or video time rendered, not a countdown. Playback begins after the full render.
- Source checks through output verification have a 180-second processing budget for up to 32 ranges and 180 seconds of footage; otherwise 240 seconds. Dense footage and late trims can exceed this even below the duration limit. Split the project if needed.
- Up to four inputs at a time. Allow space for up to 2 GiB of intermediate parts plus the final movie, with 512 MiB of disk headroom. Previews share a 1 GiB pool of up to four videos per server. Close unused previews. Unclaimed previews expire after 30 seconds, otherwise after ten minutes without access.
- One video track and zero or one mono/stereo audio track per clip. Audio becomes stereo AAC at 48 kHz. Missing or muted sections are silent. A project with no audio tracks exports video only. Extra video, cover images, multiple audio tracks, subtitle streams and unknown tracks are rejected. Music beds, transitions and unsupported plan instructions block rendering.
- Camera data streams are accepted but not copied. Proxies, posters and rendered movies disable source tag and chapter copying, including location, recording time and timecode. New containers still have technical tags. This does not remove information visible in the image, captions or sound. Stop the editor and re-ingest older projects **on a copy** to rebuild older proxies and posters; opening an old workspace alone does not sanitize it or existing exports.
- Single trusted user, loopback only. Do not expose the port, use untrusted workspaces, or share the workspace, plans, history, local URLs or terminal output. They can reveal personal filenames, media and paths. No analytics, uploads or AI integrations are enabled.

This version finishes at **30 fps only**, not 59.94 fps. Work on copies. If the editor detects unsupported instructions, it warns and blocks preview and export rather than removing those instructions. Unknown items may not appear in the editing controls. Keep the original workflow for 59.94 fps delivery, custom effects, audio mixing and projects that require those instructions.

## Choose a caption font

The single-clip overlay uses the browser font. Check **通し再生** for the actual burned-in typeface, line breaks and position. By default this uses the Mac font listed above. To use a different local font, you need a readable non-symlink TTF, OTF or TTC file that you have permission to use, plus Fontconfig's `fc-scan` on PATH. Nothing is downloaded. Check that the font includes all characters in your captions.

```sh
python3 desk.py --check --font "/path/to/font.ttf"
python3 desk.py --demo --font "/path/to/font.ttf"
```

Replace the example with your own file. The font path is not saved in the plan or sent to the browser. Supply the same `--font` when reopening with `--work`; the demo's Reopen line uses a placeholder. Invalid selections stop the operation. Remove the option to deliberately return to the default. Font and style changes do not create a new revision or authorize replacing a previous export.

## Customize with a local assistant

No AI is needed. For a reversible styling change, ask an assistant: *Suggest JSON only for a 28 px caption with a 64 px bottom margin. Do not access my footage or project.* Inspect the result: `{"size":28,"bottom":64}`. Put it in a separate `subtitles.json` **outside** this source folder. Start with `python3 desk.py --demo --settings "/path/to/subtitles.json"`. Use size 20–36 and bottom 12–180 in 540p units. They double at 1080p. Omit the option to restore defaults.

An authorized local editor can read `GET /api/plan` and submit the complete edited object to `POST /api/plan` with the same `rev`. Preserve other fields and the exact caption key/value `"kind":"字"`. Mark proposed captions with `"by":"ai"` for manual review. Existing nonempty author markers still require review. On HTTP 409 reload the latest revision and reconcile changes; do not overwrite the file directly. Never send private plans to an external service.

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
