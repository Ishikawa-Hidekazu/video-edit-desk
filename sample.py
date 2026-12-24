"""Synthetic project for the editor and render tests. Run from the project root."""
from pathlib import Path
import subprocess

import ingest
from plans import PlanStore


def sample(root, pending=True):
    if Path(__file__).resolve().parent in root.resolve().parents or root.resolve() == Path(__file__).resolve().parent:
        raise ValueError("リポジトリの外を指定してください。")
    if not root.is_dir() or any(root.iterdir()):
        raise ValueError("空のフォルダーを指定してください。")
    source = root / "source"
    source.mkdir()
    workspace = root / "workspace"
    for name, color in [("A.mp4", "red"), ("B.mp4", "blue"), ("C.mp4", "green")]:
        subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-n", "-f", "lavfi", "-i",
                        f"color=c={color}:s=320x180:r=30:d=3", "-an", "-c:v", "libx264",
                        str(source / name)], check=True)
    ingest.main(source, workspace)
    store = PlanStore(workspace)
    plan = store.load()
    plan["order"] = ["B.mp4", "C.mp4", "A.mp4"]
    proposal = {"by": "sample"} if pending else {}
    plan["clips"] = {
        "A.mp4": {"ranges": [{"id": "a", "in": 1, "out": 2.5}],
                  "marks": [{"id": "a1", "kind": "字", "t": 1.5, "text": "朝の光", **proposal}]},
        "B.mp4": {"ranges": [{"id": "b", "in": 0.5, "out": 2}],
                  "marks": [{"id": "b1", "kind": "字", "t": 1, "text": "青い空", **proposal}]},
        "C.mp4": {"skip": True, "ranges": [{"id": "c", "in": 0, "out": 3}], "marks": []},
    }
    store.save(plan)
    return workspace


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="無音のテスト用プロジェクトを作成")
    parser.add_argument("directory", type=Path, help="空のフォルダー")
    args = parser.parse_args()
    try:
        print(sample(args.directory))
    except ValueError as error:
        parser.error(str(error))
