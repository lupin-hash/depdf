"""Windows x64 build. Run from the checkout root with Python 3.10+."""
from pathlib import Path
import os, hashlib, shutil, subprocess, struct, zipfile, urllib.request, sys, re

root = Path(__file__).resolve().parents[1]
os.chdir(root)
src = Path("windows/desktop")
cache = Path("build/exe")
cache.mkdir(parents=True, exist_ok=True)
out = Path("dist/desktop")
csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
version = os.getenv("DEPDF_VERSION", "1.0.0.2")
key = (src/"update-public.xml").read_text().strip()
assert re.fullmatch(r"\d+\.\d+\.\d+\.\d+", version)
if not key or ("<D>" in key or '"' in key or "\n" in key or not re.fullmatch(r"<RSAKeyValue><Modulus>[A-Za-z0-9+/=]+</Modulus><Exponent>[A-Za-z0-9+/=]+</Exponent></RSAKeyValue>", key)):
    raise ValueError("Expected RSA public XML only")
(cache/"Build.cs").write_text(f'[assembly:System.Reflection.AssemblyVersion("{version}")]\nstatic class Build {{ public const string UpdateKey="{key}"; }}')
png = Path("www/icons/icon-192.png").read_bytes()
(cache/"app.ico").write_bytes(struct.pack("<HHHBBBBHHII",0,1,1,192,192,0,0,1,32,len(png),22)+png)

def archive(name, url, digest):
    dest = cache / (name + ".zip")
    if not dest.exists():
        urllib.request.urlretrieve(url, dest)
    if hashlib.sha256(dest.read_bytes()).hexdigest() != digest:
        raise ValueError("Checksum mismatch " + name)
    return zipfile.ZipFile(dest)

def compile_app(dest, files, refs, extra=()):
    subprocess.run([csc, "/nologo","/codepage:65001","/target:winexe","/platform:x64","/optimize+",
        "/win32icon:build/exe/app.ico","/out:"+str(dest), *extra, *["/r:"+str(x) for x in refs],
        cache/"Build.cs",src/"Shared.cs",*[src/x for x in files]],check=True)

if "--fast" in sys.argv and "--app" not in sys.argv:
    raise ValueError("Fast builds are for local app testing only")
if "--fast" not in sys.argv:
    if out.exists():
        if out.is_symlink() or out.resolve()!=root/"dist/desktop" or any(out.rglob("*.pdf")):
            raise ValueError("Unsafe publish directory")
        shutil.rmtree(out)
    (out/"windows").mkdir(parents=True)
    with archive("web","https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4402.50/microsoft.web.webview2.1.0.4402.50.nupkg","ce932a5fc2e49a050839434eec3d31f8ff0b7cb8e2ffcc79cb541b256f4b1f2b") as z:
        for path in ["lib/net462/Microsoft.Web.WebView2.Core.dll","lib/net462/Microsoft.Web.WebView2.WinForms.dll","runtimes/win-x64/native/WebView2Loader.dll"]:
            (out/Path(path).name).write_bytes(z.read(path))
        for path in z.namelist():
            if path.lower()=="license.txt":
                (out/"WebView2-LICENSE.txt").write_bytes(z.read(path))
    with archive("python","https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip","4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3") as z:
        z.extractall(out/"runtime")
    with archive("wheel","https://files.pythonhosted.org/packages/4a/61/d563bbccba262f9dd6d2d35ccb72593648184d886188efb12d9ce8f34dd6/pymupdf-1.28.2-cp310-abi3-win_amd64.whl","ebd244918798502d7b4504c90410d1711a4d7675a32584ca30f1bab419ecbffe") as z:
        z.extractall(out/"runtime", [n for n in z.namelist() if not n.startswith("pymupdf/mupdf-devel/")])

for path in [Path("windows/host.py"), *Path("www").rglob("*")]:
    if not path.is_file() or "__pycache__" in path.parts:
        continue
    if path.is_symlink() or path.suffix not in ".py .css .js .html .webmanifest .png .whl .json .wasm .zip".split():
        raise ValueError(path)
    (out/path).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path,out/path)
shutil.copyfile(src/"bridge.js",out/"windows/bridge.js")
compile_app(out/"DePDF.exe",["App.cs","Requests.cs","Updates.cs"],["System.Net.Http.dll", *out.glob("Microsoft.*.dll")])
compile_app(cache/"verify.exe",["Updates.cs","../../tests/desktop-updates.cs"],["System.Net.Http.dll"],["/target:exe"])
subprocess.run([cache/"verify.exe"],check=True)
if "--app" in sys.argv:
    sys.exit()
subprocess.run([out/"runtime/python.exe","-I","-B",out/"windows/host.py","--check"],check=True)
refs=["System.IO.Compression.dll","System.IO.Compression.FileSystem.dll","Microsoft.CSharp.dll"]
compile_app(out/"Remove.exe",["Setup.cs","Prerequisites.cs"],refs)
with zipfile.ZipFile(cache/"desktop.zip","w",zipfile.ZIP_DEFLATED,compresslevel=3) as package:
    for path in sorted(out.rglob("*")):
        if path.is_file():
            package.write(path,path.relative_to(out))
compile_app(Path("dist/DePDF-Setup.exe"),["Setup.cs","Prerequisites.cs"],refs,["/resource:build/exe/desktop.zip,payload"])

with (Path("dist")/"desktop-sha256.txt").open("w") as hashes:
    for name in ("DePDF-Setup.exe","desktop/DePDF.exe"):
        digest=hashlib.sha256((Path("dist")/name).read_bytes()).hexdigest()
        print(digest+"  "+name,file=hashes)
