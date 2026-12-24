"""Private stdin/stdout control channel. Never expose folder selection over HTTP."""
import contextlib
import fcntl
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import desk
import ingest
from sample import sample
from plans import PlanStore
from sequence import Unsupported


class Problem(Unsupported):
    pass


def send(**fields):
    print(json.dumps(fields), flush=True, file=sys.__stdout__)


class Progress(io.StringIO):
    def write(self, message):
        match = re.match(r"^\[(\d+)/(\d+)\]", message)
        if match:
            send(progress=f"{match[1]} / {match[2]}")
        return len(message)


def files(folder):
    if folder.is_symlink() or not folder.is_dir() or folder.resolve() != folder:
        raise Problem("素材が見つかりません。ドライブを再接続してから開き直してください。",
                      english="Source missing. Reconnect the drive at its original location and reopen.")
    result = {}
    for item in folder.iterdir():
        if item.name.startswith(".") or item.suffix.lower() not in ingest.EXT:
            continue
        if item.is_symlink() or not item.is_file():
            raise Problem("動画へのリンクや同名のフォルダーを除いてください。",
                          english="Select a folder without video links or directories named like clips.")
        st = item.stat()
        result[item.name] = f"{st.st_size}:{st.st_mtime_ns}"
    if not result:
        raise Problem("フォルダー直下に MOV、MP4、M4V がありません。素材の接続を確認してください。",
                      english="No MOV, MP4 or M4V files at the top level. Check the drive.")
    return result


def label(source):
    return " / ".join(filter(None, (source.parent.name, source.name)))


def summary(work, index):
    return dict(id=work.name, name=label(Path(index["source_dir"])),
                count=len(index["clips"]), rev=PlanStore(work).load()["rev"])


def verify(work):
    index = desk.read_index(work)
    source = Path(index["source_dir"])
    actual = files(source)
    for clip in index["clips"]:
        if clip["key"] != actual.get(clip["name"]):
            raise Problem("元の素材が変更または移動されています。元に戻すか、新規プロジェクトとして取り込んでください。",
                          english="Source changed. Restore the originals or start a separate edit.")
        for kind in ("poster", "proxy"):
            path = work / clip[kind]
            if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
                raise Problem("プレビューが不足しています。元のプロジェクトを残して新規に取り込んでください。",
                              english="Missing previews. Keep the original project and create a separate edit.")
    return source


def inspect_source(root, source):
    if not source.is_absolute() or source == root or root in source.parents or source in root.parents:
        raise Problem("素材と作業場所には別々のフォルダーを使ってください。",
                      english="Keep the source and library separate.")
    return files(source)


def open_demo(root):
    """The demo has its own persistent workspace outside the project list."""
    folder = root / "Demo"
    work = folder / "workspace"
    if folder.is_symlink() or work.is_symlink():
        raise Problem("デモの保存先を確認してください。", english="Check the demo folder.")
    if not folder.exists():
        if shutil.disk_usage(root).free < 1024**3:
            raise Problem("デモの作成に1 GiB以上必要です。", english="The demo needs 1 GiB free.")
        folder.mkdir(mode=0o700)
        try:
            with contextlib.redirect_stdout(Progress()):
                sample(folder)
        except BaseException:
            # Only a brand-new, failed demo is disposable. Never replace a saved edit.
            shutil.rmtree(folder)
            raise
    if not work.is_dir() or desk.read_index(work)["source_dir"] != str(folder / "source"):
        raise Problem("デモの保存先を確認してください。", english="Check the saved demo workspace.")
    return work


def create(root, source, before):
    if shutil.disk_usage(root).free < 1024**3:
        raise Problem("保存先の空き容量を増やしてください。", english="Free up storage before importing.")
    work = root / uuid.uuid4().hex
    staging = root / ("." + work.name)
    staging.mkdir(mode=0o700)
    try:
        with contextlib.redirect_stdout(Progress()):
            ingest.main(source, staging)
        verify(staging)
        if files(source) != before:
            raise Problem("取り込み中に素材が変わりました。変更を終えてから再試行してください。",
                          english="Source changed during import. Wait for changes to finish and retry.")
        staging.rename(work)
        return work
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def projects(root, source=None):
    rows = []
    for work in root.iterdir():
        if work.is_symlink() or not re.fullmatch("[a-f0-9]{32}", work.name) or not work.is_dir():
            continue
        try:
            index = desk.read_index(work)
            if source is None or index["source_dir"] == str(source):
                rows.append((work.stat().st_mtime_ns, summary(work, index)))
        except (OSError, ValueError, KeyError, TypeError):
            if source is None:
                rows.append((0, dict(id=work.name, name="読み込み不可 / Unavailable", count=0, rev=0)))
    return [row for _, row in sorted(rows, key=lambda pair: pair[0], reverse=True)]


@contextlib.contextmanager
def session(work):
    verify(work)
    with desk.make_server(work) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.1,))
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def serve(root, commands):
    send(projects=projects(root))
    for line in commands:
        try:
            command = json.loads(line)
            if command == {"action": "demo"}:
                desk.diagnose()
                work = open_demo(root)
            elif command["action"] in ("inspect", "new", "separate"):
                source = Path(command["source"])
                before = inspect_source(root, source)
                matches = projects(root, source)
                if command["action"] == "inspect" or (matches and command["action"] != "separate"):
                    send(choice=dict(name=label(source), count=len(before), matches=matches,
                                     available=shutil.disk_usage(root).free))
                    continue
                desk.diagnose()
                work = create(root, source, before)
            elif command["action"] == "open" and re.fullmatch("[a-f0-9]{32}", command["id"]):
                work = root / command["id"]
                if work.is_symlink() or not work.is_dir():
                    raise Problem("プロジェクトが見つかりません。", english="Project not found.")
                desk.diagnose()
            else:
                raise Problem("プロジェクトを選択してください。", english="Choose a project.")
            row = summary(work, desk.read_index(work))
            if command["action"] == "demo":
                row.update(id="demo", name="Demo")
            with session(work) as port:
                send(project=row, port=port)
                # Only close or EOF can leave the current project.
                for line in commands:
                    if json.loads(line) == {"action": "close"}:
                        break
                else:
                    return
            send(projects=projects(root))
        except Unsupported as error:
            send(error=str(error), english=error.english, projects=projects(root))
        except (SystemExit, subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError):
            send(error="取り込み・再開に失敗しました。動画形式、空き容量、フォルダーへのアクセスを確認してください。",
                 english="Could not import or reopen. Check the format, free space and folder access.",
                 projects=projects(root))


def main():
    os.umask(0o077)
    root = Path(sys.argv[1])
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink():
        raise Problem("プロジェクトの保存先を確認してください。")
    # Keep FFmpeg from consuming commands intended for this process.
    commands = os.fdopen(os.dup(0), encoding="utf-8")
    with commands, open(os.devnull, "rb") as null, open(root / ".lock", "a") as lock:
        os.dup2(null.fileno(), 0)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Problem("別の Video Edit Desk が起動中です。", english="Video Edit Desk is already running.") from None
        serve(root.resolve(), commands)


if __name__ == "__main__":
    try:
        main()
    except Problem as error:
        send(error=str(error), english=error.english)
    except OSError:
        send(error="プロジェクトの保存先にアクセスできません。", english="Cannot access the project library.")
