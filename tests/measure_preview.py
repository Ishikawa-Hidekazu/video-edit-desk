"""Optional transport-only test. Run each size in a fresh server process."""
from pathlib import Path
import resource
import subprocess
import sys
import tempfile
from threading import Thread
import tracemalloc

from desk import make_server

# Run the receiver out of process so that it cannot inflate server measurements.
CLIENT = """
import http.client, sys
conn = http.client.HTTPConnection("127.0.0.1", int(sys.argv[1]), timeout=5)
conn.request("GET", sys.argv[2], headers={"Range": "bytes=0-"})
with conn.getresponse() as response:
    assert response.status == 206
    total = 0
    while chunk := response.read(65536):
        total += len(chunk)
    assert total == int(sys.argv[3])
conn.close()
"""


def measure(size):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "index.json").write_text('{"source_dir":"fixture","clips":[]}')
        with make_server(root) as server:
            sparse = root / "fixture.mp4"
            with sparse.open("wb") as out:
                out.truncate(size)
            url = server.previews.register(sparse, 1, 540)["url"]
            sparse.unlink()
            thread = Thread(target=server.serve_forever, args=(0.025,))
            thread.start()
            try:
                tracemalloc.start()
                subprocess.run([sys.executable, "-B", "-c", CLIENT, str(server.server_port),
                                url, str(size)], timeout=10, check=True)
                peak = tracemalloc.get_traced_memory()[1]
                tracemalloc.stop()
                rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                print(size // 1024**2, "MiB transferred; peak traced KiB", round(peak / 1024, 1),
                      "peak process RSS MiB", round(rss / (1024**2 if sys.platform == "darwin" else 1024), 2))
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    if sys.argv[1:] not in (["1"], ["32"]):
        raise SystemExit("Choose 1 or 32 MiB")
    measure(int(sys.argv[1]) * 1024**2)
