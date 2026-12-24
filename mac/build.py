"""Build a local, ad hoc signed app without installing it or bundling dependencies."""
import argparse
from pathlib import Path
import plistlib
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
RUNTIME = ("desk.py ingest.py jobs.py plans.py previews.py render.py sample.py sequence.py tracks.py "
           "web/index.html web/desk.css web/desk.js web/language.js mac/host.py LICENSE").split()


def build(destination):
    bundle = destination.resolve() / "Video Edit Desk.app"
    bundle.mkdir()
    contents = bundle / "Contents"
    executable = contents / "MacOS" / "VideoEditDesk"
    executable.parent.mkdir(parents=True)
    for name in RUNTIME:
        source = ROOT / name
        if source.is_symlink() or not source.is_file():
            raise ValueError(name)
        target = contents / "Resources" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    (contents / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleName": "Video Edit Desk",
        "CFBundleExecutable": executable.name,
        "CFBundleIdentifier": "co.ishikawa.video-edit-desk.local",
        "CFBundlePackageType": "APPL",
        "CFBundleVersion": "1",
        "NSHighResolutionCapable": True,
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        "NSRemovableVolumesUsageDescription": "選択したフォルダーの動画を読み込みます。",
    }))
    subprocess.run(["swiftc", "-O", "mac/main.swift", "mac/Desktop.swift", "mac/Worker.swift", "-o", executable],
                   cwd=ROOT, check=True)
    subprocess.run(["codesign", "--sign", "-", "--timestamp=none", bundle], check=True)
    subprocess.run(["codesign", "--verify", "--strict", bundle], check=True)
    print(bundle)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="Existing empty output directory")
    build(parser.parse_args().destination)
