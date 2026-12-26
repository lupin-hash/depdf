"""Check the generated debug APK against the shared web engine before device tests."""
from pathlib import Path
import hashlib
import shutil
import zipfile

root = Path(__file__).resolve().parents[1]
apk = root / "app/build/outputs/apk/debug/app-debug.apk"
with zipfile.ZipFile(apk) as package:
    broken = package.testzip()
    if broken:
        raise ValueError(f"Damaged APK entry: {broken}")
    files = package.namelist()
    if "AndroidManifest.xml" not in files or "classes.dex" not in files:
        raise ValueError("Missing Android app code")
    for member in files:
        path = Path(member)
        if path.suffix.lower() in {".exe", ".dll", ".pdf", ".pfx", ".keystore", ".jks", ".pyc", ".dpapi"} or "__pycache__" in path.parts:
            raise ValueError(f"Unexpected APK asset: {member}")
    checked = 0
    for path in (root / "www").rglob("*"):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        asset = "assets/public/" + path.relative_to(root / "www").as_posix()
        if package.read(asset) != path.read_bytes():
            raise ValueError(f"Android asset mismatch: {asset}")
        checked += 1
delivery = root / "dist/DePDF-debug.apk"
delivery.parent.mkdir(exist_ok=True)
shutil.copyfile(apk, delivery)
digest = hashlib.sha256(delivery.read_bytes()).hexdigest()
delivery.with_suffix(".sha256").write_text(f"{digest}  {delivery.name}\n")
print(f"Verified {checked} web assets in {delivery.name} ({digest})")
