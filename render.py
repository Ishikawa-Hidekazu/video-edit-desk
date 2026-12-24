"""Local renders. A preview uses the exact same encoder as final output."""
from collections import Counter
from contextlib import contextmanager
from contextvars import ContextVar
from fractions import Fraction
from functools import lru_cache
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from jobs import committing, current_job, progress
from plans import Conflict, decode, revision
from sequence import FPS, Unsupported, sequence
from tracks import MOV_FLAGS, select_tracks

FONT = Path("/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc")
DEFAULT_STYLE = {"size": 32, "bottom": 48}
LIMITS = {height: {"cuts": 64, "seconds": 600} for height in (540, 1080)}
LONG_TIMEOUT = 240
_deadline = ContextVar("movie_deadline", default=None)
BATCH_SIZE = 4
MIB = 1024**2
PARTS_LIMIT = 2048 * MIB
RESERVE = 512 * MIB
AAC = ["-c:a", "aac", "-b:a", "160k", "-ar", "48000"]
SEEK_AFTER = 15 * FPS
MAX_PACKETS = 18000
SCAN_BUDGET = 256 * MIB


def style_for(path=None):
    if path is None:
        return DEFAULT_STYLE.copy()
    file = Path(path).resolve(strict=True)
    if Path(__file__).resolve().parent in file.parents or file.name != "subtitles.json":
        raise Unsupported("設定はリポジトリ外の subtitles.json を指定してください。")
    custom = decode(file.read_bytes())
    if not isinstance(custom, dict) or custom.keys() - DEFAULT_STYLE.keys():
        raise Unsupported("字幕設定は size と bottom だけに対応しています。")
    style = {**DEFAULT_STYLE, **custom}
    if (not all(type(v) is int for v in style.values())
            or not 20 <= style["size"] <= 36 or not 12 <= style["bottom"] <= 180):
        raise Unsupported("size は20〜36、bottom は12〜180の整数にしてください。")
    return style


def encoder():
    binary = shutil.which("ffmpeg")
    if not binary:
        raise Unsupported("FFmpeg が見つかりません。",
                          english="FFmpeg was not found.")
    full = Path(binary).parent.parent / "opt/ffmpeg-full/bin/ffmpeg"
    return str(full if full.is_file() else Path(binary).absolute())


def run(args, cwd, *, timeout=180):
    if (deadline := _deadline.get()) is not None:
        timeout = min(timeout, remaining(deadline))
    try:
        job = current_job.get()
        if job is not None:
            return job.execute(args, cwd, timeout)
        return subprocess.run(args, cwd=cwd, capture_output=True, check=True, timeout=timeout).stdout
    except subprocess.TimeoutExpired as exc:
        raise Unsupported("処理時間の上限です。範囲を短くするか素材を分けてください。",
                          english="Render timed out. Shorten the ranges or split the project.") from exc
    except (subprocess.SubprocessError, OSError) as exc:
        raise Unsupported("動画処理に失敗しました。素材と FFmpeg の構成を確認してください。",
                          english="Video processing failed. Check your clips and FFmpeg configuration.") from exc


def font_path(value=None):
    if value is None:
        if not FONT.is_file():
            raise Unsupported("既定の書体がありません。--font で使用可能な書体を指定してください。",
                              english="Default font unavailable. Use --font to specify a compatible font.")
        return FONT
    font_error_en = "Cannot read the font. Choose a usable TTF, OTF or TTC with --font."
    error = "指定書体を読み込めません。--font に使用可能なTTF・OTF・TTCを指定してください。"
    try:
        path = Path(value).absolute()
        if path.is_symlink() or path.suffix.lower() not in (".ttf", ".otf", ".ttc") or not path.is_file():
            raise Unsupported(error,
                              english=font_error_en)
        if not shutil.which("fc-scan"):
            raise Unsupported("書体の指定には fc-scan が必要です。既定の書体なら --font を外してください。",
                              english="Custom fonts require fc-scan. Omit --font to use the default.")
        # drawtext may silently select another font when the requested file is invalid.
        try:
            family = run(["fc-scan", "--format", "%{family}", "--", str(path)], Path.cwd(), timeout=5)
        except Unsupported:
            raise Unsupported(error,
                              english=font_error_en) from None
        if not family.strip():
            raise Unsupported(error,
                              english=font_error_en)
        return path
    except OSError:
        raise Unsupported(error,
                          english=font_error_en) from None


def diagnose(font=None):
    if not shutil.which("ffprobe"):
        raise Unsupported("ffprobe が見つかりません。",
                          english="ffprobe was not found.")
    binary = encoder()
    font_path(font)
    for tool in {binary, "ffmpeg"}:
        encoders = run([tool, "-hide_banner", "-encoders"], Path.cwd())
        if b" libx264 " not in encoders or b" aac " not in encoders:
            raise Unsupported("libx264 と AAC のエンコーダーが必要です。",
                              english="Enable the libx264 and AAC encoders.")
    if b"Filter drawtext" not in run([binary, "-hide_banner", "-h", "filter=drawtext"], Path.cwd()):
        raise Unsupported("drawtext 対応の FFmpeg を PATH に指定してください。",
                          english="Use an FFmpeg build with drawtext on PATH.")
    run(["ffprobe", "-version"], Path.cwd())


def probe(path, cwd):
    return json.loads(run(["ffprobe", "-v", "error", "-protocol_whitelist", "file",
                           "-show_entries", "stream=codec_type,nb_frames,duration,duration_ts,time_base,start_time,channels,sample_rate,width,height,avg_frame_rate:stream_disposition=attached_pic,timed_thumbnails",
                           "-of", "json", str(path)], cwd))["streams"]


def sources_for(root, index, cuts):
    folder = Path(index["source_dir"])
    if not folder.is_absolute() or not folder.is_dir() or folder.resolve() != folder:
        raise Unsupported("元素材のフォルダーが見つかりません。ドライブを再接続し、元の場所に戻して再試行してください。",
                          english="Source folder missing. Reconnect the drive at the original location.")
    if folder == root or folder in root.parents or root in folder.parents:
        raise Unsupported("作業フォルダーと素材フォルダーを分けてください。",
                          english="Keep the workspace and source folder separate.")
    clips = {clip["name"]: clip for clip in index["clips"]}
    paths = {}
    offsets = {}
    names = dict.fromkeys(c.name for c in cuts)
    for i, name in enumerate(names):
        progress("sources", i, len(names))
        path = folder / name
        if (path.parent != folder or path.is_symlink() or not path.is_file()
                or path.suffix.lower() not in (".mp4", ".mov", ".m4v")):
            raise Unsupported(f"{name}: 元素材が見つかりません。ドライブを再接続し、元の場所を確認して再試行してください。",
                              english=f"{name}: Source missing. Reconnect the drive and check the original location.")
        st = path.stat()
        if clips[name].get("key") != f"{st.st_size}:{st.st_mtime_ns}":
            raise Unsupported(f"{name}: 元素材が変わっています。再取り込みを確認してください。",
                              english=f"{name}: Source changed. Check whether you need to ingest it again.")
        try:
            video, audio = select_tracks(probe(path, root))
        except Unsupported as exc:
            raise Unsupported(f"{name}: {exc}",
                              english=f"{name}: {exc.english}") from exc
        if audio:
            offsets[name] = float(audio["start_time"]) - float(video["start_time"])
        paths[name] = path
    progress("sources", len(names), len(names))
    return paths, offsets


def audio_filter(i, cut, offsets):
    # 48 kHz / 30 fps = exactly 1600 samples per frame.
    samples = 48000 // FPS
    if cut.mute or cut.name not in offsets:
        signal = "anullsrc=r=48000:cl=stereo"
        start = 0
    else:
        delay = offsets[cut.name]
        signal = (f"[{i}:a:0]asetpts=PTS-STARTPTS+({delay:.9f})/TB,"
                  "aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,apad")
        start = cut.start * samples
    end = start + cut.length * samples
    return f"{signal},atrim=start_sample={start}:end_sample={end},asetpts=N/SR/TB[a{i}]"


def subtitles(cuts, tmp, binary, style, scale, font):
    cues = [cue for cut in cuts for cue in cut.cues]
    if not cues:
        return []
    if b"Filter drawtext" not in run([binary, "-hide_banner", "-h", "filter=drawtext"], tmp):
        raise Unsupported("日本語フォントと drawtext 対応の FFmpeg が必要です。",
                          english="A Japanese font and FFmpeg with drawtext are required.")
    (tmp / "font.ttc").symlink_to(font_path(font))
    filters = []
    base = cuts[0].offset
    for i, cue in enumerate(cues):
        # Keep even quotes, line breaks and %{...} out of the filter language.
        (tmp / f"{i}.txt").write_text(cue.text, encoding="utf-8")
        filters.append(f"drawtext=fontfile=font.ttc:textfile={i}.txt:expansion=none:"
                       f"fontsize={style['size']*scale}:fontcolor=white:borderw={2*scale}:bordercolor=black:"
                       f"x=(w-text_w)/2:y=h-text_h-{style['bottom']*scale}:enable='between(n,{cue.start-base},{cue.end-base-1})'")
    return filters


def regular_video(info):
    # Decode order can differ from presentation order. Require the complete
    # timestamp grid, including the final packet, not merely the stated FPS.
    video, = info["streams"]
    packets = info["packets"]
    if (video["codec_type"] != "video" or video["codec_name"] != "h264"
            or video["start_pts"] != 0 or Fraction(info["format"]["start_time"]) != 0
            or not 0 < len(packets) <= MAX_PACKETS or len(packets) != int(video["nb_frames"])):
        return False
    tick = Fraction(video["time_base"])
    step = int(packets[0]["duration"])
    if (tick.numerator != 1 or step * tick not in (Fraction(1, 24), Fraction(1, 30), Fraction(1001, 30000))
            or int(video["duration_ts"]) != len(packets) * step):
        return False
    if any(int(p["duration"]) != step or "D" in p["flags"] or "C" in p["flags"] for p in packets):
        return False
    return (sorted(p["pts"] for p in packets) == list(range(0, len(packets) * step, step))
            and any("K" in p["flags"] and 0 < p["pts"] * tick <= 12 for p in packets))


@lru_cache(maxsize=64)
def can_seek(path, fingerprint):
    # The key includes file identity and change time. Cache only the decision.
    try:
        data = run(["ffprobe", "-v", "error", "-protocol_whitelist", "file",
                    "-read_intervals", f"%+#{MAX_PACKETS+1}", "-show_entries",
                    "stream=codec_type,codec_name,start_pts,time_base,nb_frames,duration_ts:"
                    "format=start_time:packet=pts,duration,flags", "-of", "json=compact=1", str(path)],
                   path.parent, timeout=3)
        return regular_video(json.loads(data))
    except (ValueError, TypeError, KeyError, ZeroDivisionError):
        return False


def seekable_sources(paths, cuts, offsets):
    late = Counter(c.name for c in cuts if c.start >= SEEK_AFTER and c.name not in offsets)
    selected = set()
    budget = SCAN_BUDGET
    for name, count in late.most_common():
        if count < 2:
            break
        path = Path(paths[name]).absolute()
        st = path.stat()
        if st.st_size > budget:
            continue
        budget -= st.st_size
        key = (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
        if can_seek(path, key):
            selected.add(name)
    return selected


def encode_group(binary, output, paths, cuts, offsets, style, height, deadline, seekable, budget=None, font=None):
    tmp = output.parent
    scale = height // 540
    width = 960 * scale
    args = [binary, "-v", "error", "-nostdin", "-n", "-xerror", "-filter_complex_threads", "2"]
    filters = []
    for i, cut in enumerate(cuts):
        args.extend(["-protocol_whitelist", "file", "-threads", "1"])
        timing = f"setpts=PTS-STARTPTS,fps={FPS},trim=start_frame={cut.start}:end_frame={cut.end}"
        if cut.name in seekable and cut.start >= SEEK_AFTER:
            # Subtract whole seconds in the input clock. Do not reset the first
            # decoded PTS before fps: that would change the 29.97 -> 30 phase.
            seconds = cut.start // FPS - 2
            args.extend(["-ss", str(seconds)])
            base = seconds * FPS
            timing = f"fps={FPS},trim=start_pts={cut.start-base}:end_pts={cut.end-base}"
        args.extend(["-i", str(paths[cut.name])])
        if offsets:
            filters.append(audio_filter(i, cut, offsets))
        filters.append(f"[{i}:v:0]{timing},setpts=PTS-STARTPTS,"
                       f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                       f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,sidedata=mode=delete[v{i}]")
    chain = "".join(f"[v{i}]" for i in range(len(cuts)))
    # concat estimates a zero duration for an isolated first frame. Re-clock
    # the already-CFR images by count instead of dropping duplicate PTS.
    video = [f"{chain}concat=n={len(cuts)}:v=1:a=0", f"settb=1/{FPS}", "setpts=N"]
    video.extend(subtitles(cuts, tmp, binary, style, scale, font))
    filters.append(",".join(video) + "[out]")
    part = output.suffix == ".mov"
    audio_args = ["-an"]
    if offsets:
        audio = "".join(f"[a{i}]" for i in range(len(cuts)))
        filters.append(f"{audio}concat=n={len(cuts)}:v=0:a=1,asetpts=N/SR/TB[sound]")
        audio_args = ["-map", "[sound]"] + (["-c:a", "pcm_f32le"] if part else AAC)
    # A one-frame tail has no B-frame delay. Keep DTS == PTS in every part.
    flags = ["-bf", "0"] if part else ["-movflags", "+faststart"]
    if current_job.get() is not None:
        flags.extend(["-progress", "pipe:1", "-nostats"])
    if budget is not None:
        flags.extend(["-fs", str(budget)])
    run(args + ["-filter_complex", ";".join(filters), "-map", "[out]", *audio_args, *MOV_FLAGS,
                "-r", str(FPS), "-c:v", "libx264", "-threads:v", "2", "-preset", "veryfast", "-crf", "18",
                "-movie_timescale", "48000", *flags, str(output)], tmp, timeout=remaining(deadline))
    if budget is not None and output.stat().st_size >= budget:
        raise Unsupported("一時容量の上限です。範囲を短くしてください。",
                          english="Temporary file limit reached. Shorten the ranges.")
    verify_output(output, height, sum(c.length for c in cuts), bool(offsets), part=part)


def verify_output(output, height, frames, audio, *, part=False):
    streams = probe(output, output.parent)
    if [s.get("codec_type") for s in streams] != (["video", "audio"] if audio else ["video"]):
        raise Unsupported("出力トラックの構成が一致しません。",
                          english="Unexpected output track layout.")
    width = 960 * (height // 540)
    if not streams or (streams[0].get("width"), streams[0].get("height"),
                       streams[0].get("avg_frame_rate")) != (width, height, f"{FPS}/1"):
        raise Unsupported("生成された動画の解像度またはフレームレートが一致しません。",
                          english="The output resolution or frame rate does not match.")
    if int(streams[0].get("nb_frames", 0)) != frames:
        raise Unsupported("出力のフレーム数が範囲と一致しません。",
                          english="The output frame count does not match the selected ranges.")
    if audio and (len(streams) != 2 or streams[1]["codec_type"] != "audio"
                  or streams[1].get("time_base") != "1/48000" or streams[1].get("channels") != 2
                  or abs(float(streams[1]["start_time"])) > 1 / 48000
                  or abs(int(streams[1].get("duration_ts", -1)) - frames * (48000 // FPS)) > (0 if part else 1)):
        raise Unsupported("出力の映像と音声の長さが一致しません。",
                          english="The output audio and video durations do not match.")


def remaining(deadline):
    seconds = deadline - time.monotonic()
    if seconds <= 0:
        raise Unsupported("処理時間の上限です。範囲を短くしてください。",
                          english="Render timed out. Shorten the ranges.")
    return seconds


def part_budget(tmp, used):
    # Keep the parts and final remux on the same disk, with room for headers and AAC.
    free = shutil.disk_usage(tmp).free - RESERVE - 16 * MIB
    budget = min(PARTS_LIMIT - used, (free - used) // 2)
    if budget < MIB:
        raise Unsupported("一時容量が不足しています。空き容量と範囲を確認してください。",
                          english="Not enough temporary space. Check disk space and the selected ranges.")
    return budget


def render(tmp, paths, cuts, offsets, style, height=540, *, timeout=180, max_bytes=None, font=None):
    binary = encoder()
    deadline = time.monotonic() + timeout
    output = tmp / "render.mp4"
    frames = sum(c.length for c in cuts)
    seekable = seekable_sources(paths, cuts, offsets)
    if len(cuts) <= BATCH_SIZE:
        progress("encode", 0, frames)
        budget = min(max_bytes or PARTS_LIMIT, shutil.disk_usage(tmp).free - RESERVE)
        if budget < MIB:
            raise Unsupported("動画用の空き容量が不足しています。",
                              english="Not enough disk space for video.")
        encode_group(binary, output, paths, cuts, offsets, style, height, deadline, seekable, budget, font)
        remaining(deadline)
        return output

    # Reserve space for the uncompressed stereo track before encoding any parts.
    pcm = frames * (48000 // FPS) * 2 * 4 if offsets else 0
    if part_budget(tmp, 0) < pcm + MIB:
        raise Unsupported("分割音声用の空き容量が不足しています。",
                          english="Not enough disk space for audio segments.")
    with tempfile.TemporaryDirectory(dir=tmp) as folder:
        work = Path(folder)
        used = 0
        playlist = []
        for start in range(0, len(cuts), BATCH_SIZE):
            group = cuts[start:start+BATCH_SIZE]
            progress("encode", group[0].offset, frames)
            part = work / str(start) / "part.mov"
            part.parent.mkdir()
            encode_group(binary, part, paths, group, offsets, style, height, deadline, seekable,
                         budget=part_budget(work, used), font=font)
            used += part.stat().st_size
            playlist.append(f"file {start}/part.mov\n")

        # Only generated relative paths. The concat demuxer opens one MOV at a time.
        progress("join", frames, frames)
        (work / "parts.txt").write_text("".join(playlist), encoding="ascii")
        cap = used + 16 * MIB
        if max_bytes is not None:
            cap = min(cap, max_bytes)
        if shutil.disk_usage(work).free < RESERVE + cap:
            raise Unsupported("連結用の空き容量が不足しています。",
                              english="Not enough disk space to join the segments.")
        sound = ["-map", "0:a:0", "-af", "asetpts=N/SR/TB", *AAC] if offsets else ["-an"]
        run([binary, "-v", "error", "-nostdin", "-n", "-xerror", "-protocol_whitelist", "file",
             "-f", "concat", "-safe", "1", "-i", "parts.txt", "-map", "0:v:0", "-c:v", "copy",
             *sound, *MOV_FLAGS, "-movie_timescale", "48000", "-movflags", "+faststart", "-fs", str(cap),
             str(output.absolute())], work, timeout=remaining(deadline))
        if output.stat().st_size >= cap:
            raise Unsupported("連結用の容量上限です。範囲を短くしてください。",
                              english="Joining the segments would exceed the size limit. Shorten the ranges.")
        progress("verify", frames, frames)
        verify_output(output, height, frames, bool(offsets))
        remaining(deadline)
    return output


def check_limits(height, cuts):
    if type(height) is not int or height not in LIMITS:
        raise Unsupported("解像度は540pまたは1080pを選択してください。",
                          english="Choose 540p or 1080p.")
    limit = LIMITS[height]
    over = sum(c.length for c in cuts) - limit["seconds"] * FPS
    if len(cuts) > limit["cuts"] or over > 0:
        why = f"{len(cuts)-limit['cuts']}範囲超過" if len(cuts) > limit["cuts"] else f"{over}コマ超過"
        raise Unsupported(f"{height}pは{limit['cuts']}範囲、合計{limit['seconds']}秒までです（{why}）。",
                          english=f"{height}p allows up to {limit['cuts']} ranges and {limit['seconds']} seconds in total.")


@contextmanager
def time_limit(seconds):
    deadline = time.monotonic() + seconds
    token = _deadline.set(deadline)
    try:
        yield deadline
    finally:
        _deadline.reset(token)


@contextmanager
def movie(store, index, rev, *, final, style=None, height=540, max_bytes=None, font=None):
    plan = store.load()
    if revision(rev) != plan["rev"]:
        raise Conflict(plan["rev"])
    cuts = sequence(plan, index, final=final)
    check_limits(height, cuts)
    exports = store.root / "exports"
    suffix = "" if height == 540 else "-1080p"
    dest = exports / f"rev-{rev}{suffix}.mp4"
    if final:
        if exports.is_symlink():
            raise Unsupported("出力先にリンクがあります。",
                              english="The output path contains a symbolic link.")
        if dest.exists() or dest.is_symlink():
            raise Unsupported("この版の出力先は使用済みです。上書きしません。",
                              english="An export for this revision already exists. It will not be overwritten.")
    frames = sum(c.length for c in cuts)
    timeout = LONG_TIMEOUT if len(cuts) > 32 or frames > 180 * FPS else 180
    with time_limit(timeout) as deadline, tempfile.TemporaryDirectory(dir=store.root) as folder:
        paths, offsets = sources_for(store.root, index, cuts)
        result = render(Path(folder), paths, cuts, offsets, style or DEFAULT_STYLE, height,
                        timeout=remaining(deadline), max_bytes=max_bytes, font=font)
        progress("verify", frames, frames)
        if shutil.disk_usage(store.root).free < RESERVE:
            raise Unsupported("空き容量が不足しています。",
                              english="Not enough disk space.")
        latest = store.load()["rev"]
        remaining(deadline)
        if latest != rev:
            raise Conflict(latest)
        if final:
            with committing("saved"):
                exports.mkdir(mode=0o700, exist_ok=True)
                fd = os.open(exports, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
                try:
                    os.link(result, dest.name, dst_dir_fd=fd)
                except FileExistsError:
                    raise Unsupported("同じ版の出力が存在します。上書きしません。",
                                      english="An export for this revision already exists. It will not be overwritten.")
                finally:
                    os.close(fd)
        yield dest if final else result
