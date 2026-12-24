"""Opt-in, serial end-to-end test. 64 distinct synthetic files; no real media."""
import argparse
import filecmp
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
import json
from pathlib import Path
import resource
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
import time

import desk
from plans import PlanStore
from render import probe


def fixture(root):
    source = root / "synthetic"
    source.mkdir()
    work = root / "work"
    work.mkdir()
    store = PlanStore(work)
    plan = store.load()
    index = {"source_dir": str(source), "clips": []}
    # 16 groups of 1125 frames. Alternate each group, with a silent track on blue.
    for color in ("blue", "red"):
        args = ["ffmpeg", "-nostdin", "-v", "error", "-n", "-f", "lavfi", "-i",
                f"color=c={color}:s=96x54:r=30:d=10"]
        if color == "blue":
            args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono:d=10", "-c:a", "aac"]
        subprocess.run(args + ["-c:v", "libx264", "-threads", "1", "-preset", "ultrafast",
                               str(root / f"{color}.mp4")], check=True, timeout=15)
    for i in range(64):
        name = f"{i:02}.mp4"
        color = "blue" if i // 4 % 2 == 0 else "red"
        path = source / name
        shutil.copyfile(root / f"{color}.mp4", path)
        stat = path.stat()
        index["clips"].append({"name": name, "dur": 10, "key": f"{stat.st_size}:{stat.st_mtime_ns}",
                               "proxy": f"proxy/{name}.mp4", "poster": f"poster/{name}.jpg"})
        frames = (281, 281, 281, 282)[i % 4]
        clip = {"ranges": [{"in": 0, "out": frames / 30, "mute": i % 8 == 1}]}
        if i % 4 == 3:
            clip["marks"] = [{"t": (frames - 1) / 30, "text": "境界", "kind": "字"}]
        plan["clips"][name] = clip
    (work / "index.json").write_text(json.dumps(index))
    store.save(plan)
    return work


def check_boundary(path):
    # Inspect the last blue frame with its one-frame subtitle, then the first red frame.
    data = subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-threads", "1",
                                    "-ss", "37.466667", "-i", str(path), "-frames:v", "2",
                                    "-filter_threads", "1", "-vf", "scale=480:270", "-pix_fmt", "rgb24",
                                    "-f", "rawvideo", "-"], timeout=10)
    size = 480 * 270 * 3
    assert len(data) == size * 2
    for i, color in enumerate((2, 0)):
        frame = data[i*size:(i+1)*size]
        assert frame[color] > 200
        whites = sum(min(rgb) > 150 for rgb in zip(frame[0::3], frame[1::3], frame[2::3]))
        assert (whites > 10) == (i == 0), (i, whites)


def measure(server, height, operation):
    def post(path, data):
        conn = HTTPConnection(*server.server_address, timeout=255)
        try:
            conn.request("POST", "/api/" + path, json.dumps(data), {"Content-Type": "application/json"})
            response = conn.getresponse()
            payload = json.loads(response.read())
            assert response.status == 200, payload
            return payload
        finally:
            conn.close()

    job = post("render/prepare", {"operation": operation})
    start = time.monotonic()
    samples = []
    peak = 0
    root = server.store.root
    with ThreadPoolExecutor(1) as worker:
        pending = worker.submit(post, operation, dict(job, height=height, rev=1))
        while not pending.done():
            status = post("render/progress", job)
            if status["stage"] == "encode":
                samples.append(status["completed"])
                assert status["total"] == 18000
            try:
                peak = max(peak, sum(p.stat().st_size for p in root.rglob("part.mov")))
            except FileNotFoundError:
                pass
            time.sleep(.5)
        output = pending.result()
    elapsed = time.monotonic() - start
    assert samples == sorted(samples) and len(set(samples)) > 2, samples
    if operation == "export":
        path = root / output["file"]
    else:
        path = root / "received.mp4"
        conn = HTTPConnection(*server.server_address, timeout=10)
        try:
            conn.request("GET", output["url"], headers={"Range": "bytes=0-"})
            response = conn.getresponse()
            assert response.status == 206
            with path.open("xb") as f:
                shutil.copyfileobj(response, f)
            assert path.stat().st_size == output["bytes"]
        finally:
            conn.close()
            post("preview/close", {"url": output["url"]})
    video, audio = probe(path, root)
    assert int(video["nb_frames"]) == 18000 and video["height"] == height
    assert float(video["duration"]) == 600 and audio["duration_ts"] == 28800000
    assert not list(root.rglob("part.mov")) and not server.previews.items
    check_boundary(path)
    rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    print(operation, height, "elapsed s", round(elapsed, 2), "bytes", path.stat().st_size,
          "frames", video["nb_frames"], "samples", audio["duration_ts"], "progress", len(set(samples)),
          "peak sampled parts MiB", round(peak/1024**2, 1), "max child RSS MiB",
          round(rss / (1024**2 if sys.platform == "darwin" else 1024), 1), flush=True)
    return path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("height", type=int, choices=(540, 1080))
    parser.add_argument("mode", choices=("preview", "export", "both"))
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        if shutil.disk_usage(root).free < 5 * 1024**3:
            raise SystemExit("Need at least 5 GiB free")
        with desk.make_server(fixture(root)) as server:
            thread = Thread(target=server.serve_forever)
            thread.start()
            try:
                if args.mode != "export":
                    preview = measure(server, args.height, "preview/open")
                if args.mode != "preview":
                    output = measure(server, args.height, "export")
                if args.mode == "both":
                    assert filecmp.cmp(preview, output, shallow=False)
                    print("Identical preview and export")
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
