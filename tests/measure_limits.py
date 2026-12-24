"""Opt-in synthetic 540p measurements, separate from application limits."""
from pathlib import Path
import resource
import shutil
import subprocess
import sys
import tempfile
import time

from render import DEFAULT_STYLE, check_limits, probe, render
from sequence import Cut


def measure(count, length):
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        if shutil.disk_usage(tmp).free < 5 * 1024**3:
            raise SystemExit("Not enough free space for the trial")
        source = tmp / "color.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-n", "-f", "lavfi", "-i",
                        f"color=c=blue:s=96x54:r=30:d={length / 30}", "-an", "-c:v", "libx264",
                        "-threads", "1", "-preset", "ultrafast", str(source)], check=True, timeout=10)
        cuts = [Cut(source.name, 0, length, i * length, ()) for i in range(count)]
        check_limits(540, cuts)
        start = time.monotonic()
        output = render(tmp, {source.name: source}, cuts, {}, DEFAULT_STYLE, timeout=30)
        elapsed = time.monotonic() - start
        video, = probe(output, tmp)
        rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        print(count, "cuts,", video["nb_frames"], "frames,", video["duration"], "s,",
              output.stat().st_size, "bytes,", round(elapsed, 2), "s elapsed, max child RSS",
              round(rss / (1024**2 if sys.platform == "darwin" else 1024), 1), "MiB")


if __name__ == "__main__":
    cases = {"duration": (1, 6300), "ranges": (40, 3)}
    if len(sys.argv) != 2 or sys.argv[1] not in cases:
        raise SystemExit("Choose duration or ranges")
    measure(*cases[sys.argv[1]])
