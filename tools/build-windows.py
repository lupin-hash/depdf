"""Build a portable launcher and its independently downloadable UI/host update."""
import base64
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
DIST.mkdir(exist_ok=True)
bundle = DIST / "DePDF-Windows.zip"
files = [ROOT / "windows/host.py", *sorted((ROOT / "www").rglob("*"))]
with ZipFile(bundle, "w") as archive:
    for path in files:
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        if path.is_symlink() or path.suffix.lower() not in {
            ".py", ".css", ".js", ".html", ".webmanifest", ".png", ".whl", ".json", ".wasm", ".zip"
        }:
            raise ValueError(f"Unexpected app asset: {path.name}")
        archive.writestr(ZipInfo(path.relative_to(ROOT).as_posix()), path.read_bytes(), ZIP_DEFLATED)

data = bundle.read_bytes()
digest = hashlib.sha256(data).hexdigest()
bundle.with_suffix(".json").write_text(json.dumps(dict(api=1, pymupdf="1.28.2", sha256=digest)))
source = (ROOT / "DePDF-Windows.bat").read_bytes()
source = source.replace(b"$embeddedHash = ''", f"$embeddedHash = '{digest}'".encode())
with bundle.with_suffix(".bat").open("wb") as launcher:
    launcher.write(source.rstrip() + b"\r\n#BUNDLE\r\n")
    launcher.write(base64.b64encode(data) + b"\r\n")
