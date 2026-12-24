"""Single-workspace HTTP interface for Video Edit Desk."""
import argparse
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
from threading import Lock
from urllib.parse import unquote, urlsplit

from jobs import Cancelled, RenderJobs, committing
from plans import Conflict, MissingPlan, PlanStore, decode, encode, seconds, validate
from previews import PreviewPool
from render import LIMITS, diagnose, font_path, movie, style_for
from sequence import Unsupported

WEB = Path(__file__).resolve().parent / "web"
ASSETS = {"/": ("index.html", "text/html; charset=utf-8"),
          "/desk.css": ("desk.css", "text/css"),
          "/language.js": ("language.js", "text/javascript"),
          "/desk.js": ("desk.js", "text/javascript")}
MAX_BODY = 8 * 1024 * 1024


def read_index(root):
    path = root / "index.json"
    if not path.is_file() or path.is_symlink():
        raise OSError("Index unavailable")
    index = decode(path.read_bytes())
    clips = index["clips"]
    if not isinstance(clips, list) or not isinstance(index["source_dir"], str):
        raise ValueError("Invalid index")
    names = set()
    for clip in clips:
        name = clip["name"]
        if not isinstance(name, str) or not name or "/" in name or name in names:
            raise ValueError("Invalid clip")
        names.add(name)
        seconds(clip["dur"])
        for folder, suffix in (("proxy", ".mp4"), ("poster", ".jpg")):
            if clip[folder] != f"{folder}/{name}{suffix}":
                raise ValueError("Unexpected media path")
    return index


def check_edits(plan, index):
    validate(plan)
    if plan.get("source_dir", index["source_dir"]) != index["source_dir"]:
        raise ValueError("Different project")
    for clip in index["clips"]:
        edits = plan["clips"].get(clip["name"], {})
        if any(r["out"] > clip["dur"] for r in edits.get("ranges", [])):
            raise ValueError("Range outside clip")
        for mark in edits.get("marks", []):
            if mark.get("kind") == "字" and (mark["t"] > clip["dur"] or not mark["text"].strip()):
                raise ValueError("Invalid subtitle")


def byte_range(header, size):
    if header is None:
        return 0, size
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match or not any(match.groups()):
        raise ValueError()
    start, end = match.groups()
    if not start:
        lo, hi = max(0, size - int(end)), size
    else:
        lo, hi = int(start), min(size, int(end) + 1) if end else size
    if lo >= hi:
        raise ValueError()
    return lo, hi


class DeskServer(ThreadingHTTPServer):
    def service_actions(self):
        self.previews.expire()

    def server_close(self):
        if hasattr(self, "jobs"):
            self.jobs.close()
        if hasattr(self, "previews"):
            self.previews.close()
        super().server_close()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Media URLs can contain personal filenames.

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; media-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        super().end_headers()

    def send_bytes(self, data, mime, status=200):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def reply(self, data, status=200):
        self.send_bytes(encode(data), "application/json; charset=utf-8", status)

    def media(self, relative):
        root = self.server.store.root
        allowed = {c[k] for c in read_index(root)["clips"] for k in ("proxy", "poster")}
        path = root / relative
        if relative not in allowed or path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            return self.reply({"error": "not_found"}, 404)
        with path.open("rb") as stream:
            mime = "video/mp4" if relative.startswith("proxy/") else "image/jpeg"
            self.stream_file(stream.fileno(), mime)

    def stream_file(self, fd, mime):
        size = os.fstat(fd).st_size
        header = self.headers.get("Range")
        try:
            if len(self.headers.get_all("Range", [])) > 1:
                raise ValueError()
            lo, hi = byte_range(header, size)
        except ValueError:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(206 if header else 200)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(hi - lo))
        if header:
            self.send_header("Content-Range", f"bytes {lo}-{hi-1}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        self.connection.settimeout(15)
        while lo < hi:
            # Concurrent range requests must not share a seek position.
            chunk = os.pread(fd, min(hi - lo, 128 * 1024), lo)
            if not chunk:
                break
            self.wfile.write(chunk)
            lo += len(chunk)

    def get(self, path):
        store = self.server.store
        if path.startswith("/preview/"):
            with self.server.previews.stream(path) as fd:
                if fd is None:
                    return self.reply({"error": "not_found"}, 404)
                return self.stream_file(fd, "video/mp4")
        if path in ASSETS:
            name, mime = ASSETS[path]
            return self.send_bytes((WEB / name).read_bytes(), mime)
        if path.startswith("/media/"):
            return self.media(unquote(path[len("/media/"):]))
        if path == "/api/index":
            index = read_index(store.root)
            return self.reply({"clips": index["clips"], "style": self.server.style, "limits": LIMITS})
        if path == "/api/plan":
            return self.reply(store.load())
        if path == "/api/rev":
            return self.reply({"rev": store.load()["rev"]})
        if path == "/api/history":
            current = store.load()["rev"]
            return self.reply({"revisions": [n for n in store.revisions() if n < current]})
        return self.reply({"error": "not_found"}, 404)

    def render_reply(self, path, data):
        store = self.server.store
        pool = self.server.previews
        final = path == "/api/export"
        legacy = path == "/api/preview"
        height = data.get("height", 540)
        ticket = None
        with ExitStack() as response:
            if legacy:
                if not self.server.legacy_stream.acquire(blocking=False):
                    raise Unsupported("別の動画を配信中です。",
                                      english="Another video is being streamed. Try again shortly.")
                response.callback(self.server.legacy_stream.release)
            if not self.server.render_lock.acquire(blocking=False):
                raise Unsupported("別の動画を処理中です。",
                                  english="Another video is being rendered. Wait for it to finish.")
            try:
                limit = pool.budget() if path == "/api/preview/open" else None
                with movie(store, read_index(store.root), data["rev"], final=final,
                           style=self.server.style, height=height, max_bytes=limit, font=self.server.font) as file:
                    if final:
                        result = {"file": str(file.relative_to(store.root))}
                    elif legacy:
                        src = response.enter_context(file.open("rb"))
                    else:
                        with committing("ready"):
                            ticket = pool.register(file, data["rev"], height)
            except OSError:
                if ticket:
                    pool.release(ticket["url"])
                raise
            finally:
                # Finish cleanup and unlock before the client can request another render.
                self.server.render_lock.release()
            if legacy:
                self.connection.settimeout(15)
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(os.fstat(src.fileno()).st_size))
                self.end_headers()
                return shutil.copyfileobj(src, self.wfile)
            if final:
                return self.reply(result)
            try:
                self.reply(ticket)
            except OSError:
                pool.release(ticket["url"])
                raise

    def post(self, path):
        renders = ("/api/preview", "/api/preview/open", "/api/export")
        if path not in (*renders, "/api/plan", "/api/restore", "/api/preview/close",
                        "/api/render/prepare", "/api/render/cancel", "/api/render/progress"):
            return self.reply({"error": "not_found"}, 404)
        if self.headers.get_content_type() != "application/json":
            return self.reply({"error": "json_required"}, 415)
        length = int(self.headers.get("Content-Length", "0"))
        if not 0 < length <= MAX_BODY or "Transfer-Encoding" in self.headers:
            return self.reply({"error": "bad_length"}, 413)
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise ValueError()
        data = decode(raw)
        store = self.server.store
        pool = self.server.previews
        if path == "/api/render/prepare":
            if (not isinstance(data, dict) or set(data) != {"operation"}
                    or data["operation"] not in ("preview/open", "export")):
                raise ValueError()
            return self.reply({"job": self.server.jobs.prepare(data["operation"])})
        if path in ("/api/render/cancel", "/api/render/progress"):
            if not isinstance(data, dict) or set(data) != {"job"} or not isinstance(data["job"], str):
                raise ValueError()
            job = self.server.jobs.find(data["job"])
            if path == "/api/render/progress":
                return self.reply(job.snapshot())
            return self.reply({"status": job.cancel()})
        if path == "/api/preview/close":
            if not isinstance(data, dict) or set(data) != {"url"} or not isinstance(data["url"], str):
                raise ValueError()
            pool.release(data["url"])
            return self.reply({"ok": True})
        if path in renders:
            if not isinstance(data, dict) or data.keys() - {"rev", "height", "job"} or "rev" not in data:
                raise Unsupported("出力には版番号 rev と任意の解像度 height を指定してください。",
                                  english="Specify the revision and optionally the output height.")
            if "job" in data:
                if not isinstance(data["job"], str) or path == "/api/preview":
                    raise ValueError()
                job = self.server.jobs.find(data["job"])
                with job.active(path.removeprefix("/api/")):
                    return self.render_reply(path, data)
            return self.render_reply(path, data)
        if path == "/api/restore":
            saved = store.restore(data["target"], data["rev"])
        else:
            index = read_index(store.root)
            check_edits(data, index)
            data.setdefault("source_dir", index["source_dir"])
            saved = store.save(data)
        self.reply({"ok": True, "rev": saved["rev"], "saved_at": saved["saved_at"]})

    def dispatch(self):
        host = f"127.0.0.1:{self.server.server_port}"
        landing = self.command == "GET" and self.path == "/"
        if (self.headers.get_all("Host") != [host]
                or self.headers.get("Origin", "http://" + host) != "http://" + host
                or (not landing and self.headers.get("Sec-Fetch-Site") not in (None, "none", "same-origin"))):
            return self.reply({"error": "local_only"}, 403)
        try:
            path = urlsplit(self.path).path
            if self.command == "POST":
                return self.post(path)
            return self.get(path)
        except Cancelled:
            self.reply({"status": "cancelled"})
        except Conflict as exc:
            self.reply({"error": "stale", "rev": exc.rev}, 409)
        except MissingPlan:
            self.reply({"error": "missing_plan"}, 503)
        except Unsupported as exc:
            self.reply({"error": "unsupported", "message": str(exc), "english": exc.english}, 422)
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            self.reply({"error": "invalid_data"}, 400)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except OSError:
            self.reply({"error": "workspace_unavailable"}, 503)

    do_HEAD = do_GET = do_POST = dispatch


def make_server(workspace, port=0, settings=None, font=None):
    store = PlanStore(workspace)
    read_index(store.root)
    style = style_for(settings)
    selected_font = font_path(font) if font is not None else None
    server = DeskServer(("127.0.0.1", port), Handler)
    server.jobs = RenderJobs()
    server.previews = PreviewPool(store.root)
    server.style = style
    server.font = selected_font
    server.store = store
    server.render_lock = Lock()
    server.legacy_stream = Lock()
    return server


def demo_workspace():
    from sample import sample

    parent = Path(tempfile.gettempdir()).resolve()
    if parent.is_relative_to(Path(__file__).resolve().parent):
        raise Unsupported("一時フォルダーをアプリの外に指定してください。")
    if shutil.disk_usage(parent).free < 1024**3:
        raise Unsupported("サンプルには一時フォルダーに1GiB以上の空きが必要です。")
    root = Path(tempfile.mkdtemp(prefix="video-edit-desk-", dir=parent))
    print(f"Sample / サンプル（一時フォルダー）: {root}", flush=True)
    try:
        return sample(root)
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        raise Unsupported("サンプルを作成できません。FFmpegと空き容量を確認し、--demo を再実行してください。") from exc


def main():
    parser = argparse.ArgumentParser(description="Video Edit Desk")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--work", help="既存の作業フォルダー")
    mode.add_argument("--demo", action="store_true", help="診断後に新規の無音サンプルで起動")
    parser.add_argument("--check", action="store_true", help="動画処理と設定の確認のみ（作成・起動なし）")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--settings", help="リポジトリ外の subtitles.json")
    parser.add_argument("--font", help="通し再生・書き出しに使用する手元のTTF・OTF・TTC")
    args = parser.parse_args()
    if not (args.work or args.check or args.demo):
        parser.error("初回は --demo、既存の編集は --work、診断は --check を指定してください。")
    if not 0 <= args.port <= 65535:
        parser.error("ポートは0〜65535で指定してください。")
    try:
        if args.check or args.demo:
            style_for(args.settings)
            diagnose(args.font)
            print("OK: FFmpeg / ffprobe / libx264 / AAC / drawtext / 字幕設定")
            if args.check:
                return
        workspace = demo_workspace() if args.demo else args.work
        if args.demo:
            restart = ["python3", "desk.py", "--work", str(workspace)]
            if args.settings:
                restart.extend(["--settings", args.settings])
            suffix = ' --font "/path/to/font.ttf"' if args.font is not None else ""
            print("Reopen / 再開:", shlex.join(restart) + suffix, flush=True)
            if suffix:
                print("Replace the font placeholder / --font の例を同じ書体に置き換えてください。")
        server = make_server(workspace, args.port, args.settings, args.font)
    except Unsupported as exc:
        parser.error(str(exc))
    except (ValueError, KeyError, TypeError, OSError):
        parser.error("作業フォルダー、設定ファイル、使用ポートを確認してください。")
    with server:
        print("Open locally / 同じMacで開く (Ctrl+C to stop):")
        print(f"http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
