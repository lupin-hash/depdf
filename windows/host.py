"""Windows loopback host. Run with python -I windows/host.py."""
import argparse
import http.server
import json
import multiprocessing as mp
import os
from pathlib import Path
import re
import secrets
import shutil
import sys
import tempfile
import threading
import webbrowser
from urllib.parse import urlsplit

WEB = Path(__file__).resolve().parents[1] / "www"
VERSION = "1.28.2"
LIMIT = 250 * 1024**2


def file_id(value):
    if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{32}", value):
        raise ValueError("Invalid file ID")
    return value + ".pdf"


def execute(engine, cmd, data, body):
    if cmd == "rm":
        engine.close_preview_cache()
        for key in data["paths"]:
            Path(file_id(key)).unlink(missing_ok=True)
        return {}, None
    if cmd == "job":
        engine.close_preview_cache()
        job = data["job"]
        job["input"] = file_id(job["input"])
        if job["kind"] in ("unlock", "clean"):
            job["output"] = file_id(job["output"])
        result = json.loads(engine.run_job(json.dumps(job)))
        result["report"] = result["report"].replace(str(Path.cwd()) + os.sep, "")
        return result, None
    path = file_id(data["path"])
    if cmd == "put":
        engine.close_preview_cache()
        if len(list(Path.cwd().glob("*.pdf"))) >= 110:
            raise ValueError("Too many files")
        with open(path, "xb") as f:
            f.write(body)
        return {}, None
    if cmd == "get":
        content = Path(path).read_bytes()
        if data.get("discard"):
            engine.close_preview_cache()
            Path(path).unlink()
        return {}, content
    if cmd == "protected":
        return {"protected": engine.is_protected(path)}, None
    args = (path, data.get("password", ""), data.get("page", 0))
    if cmd == "preview":
        result = engine.preview_pdf(*args, data.get("zoom", 1.4), data.get("clip", ""))
        return result, result.pop("png")
    if cmd == "words":
        return {"json": engine.page_text_lines(*args)}, None
    raise ValueError("Unknown command")


def enough_memory():
    if os.name != "nt":
        return True
    import ctypes
    class Memory(ctypes.Structure):
        _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32),
                    ("total", ctypes.c_uint64), ("available", ctypes.c_uint64),
                    ("rest", ctypes.c_uint64 * 5)]
    stats = Memory()
    stats.length = ctypes.sizeof(stats)
    return bool(ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stats))
                and stats.available >= 1024**3)


def worker(pipe, directory):
    os.chdir(directory)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(WEB / "engine"))
    import pdf_engine as engine
    if engine.fitz is None or engine.fitz.VersionBind != VERSION:
        return
    engine.fitz.TOOLS.mupdf_display_errors(False)
    engine.fitz.TOOLS.mupdf_display_warnings(False)
    with engine.fitz.open() as test:
        test.new_page().insert_text((20, 30), "Ready")
        with engine.fitz.open(stream=test.tobytes(), filetype="pdf") as check:
            if check[0].get_text().strip() != "Ready":
                return
    pipe.send(("ready", VERSION))
    engine._emit = lambda message: pipe.send(("status", message))
    while True:
        try:
            request = pipe.recv()
        except EOFError:
            return
        try:
            result, binary = execute(engine, *request)
            pipe.send(("result", (result, binary)))
            del result, binary
        except Exception as exc:
            message = str(exc).replace(str(Path.cwd()) + os.sep, "")
            if not isinstance(exc, (ValueError, RuntimeError)):
                message = "PDF operation failed. Reopen the original and retry."
            pipe.send(("result", ({"error": message}, None)))
        finally:
            del request


def lock_file(path):
    handle = path.open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise
    return handle


def private_root():
    base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "DePDF" / "jobs-v1"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    for old in base.glob("session-*"):
        if not re.fullmatch(r"session-[a-z0-9_]{8}", old.name) or not (old / ".lock").is_file():
            continue
        try:
            with lock_file(old / ".lock"):
                pass
            shutil.rmtree(old)
        except OSError:
            pass
    return base


class Session:
    def __init__(self, base):
        self.key = secrets.token_hex(24)
        self.folder = tempfile.TemporaryDirectory(prefix="session-", dir=base)
        self.handle = lock_file(Path(self.folder.name) / ".lock")
        self.pipe, child = mp.Pipe()
        self.process = mp.Process(target=worker, args=(child, self.folder.name), daemon=True)
        self.process.start()
        child.close()
        self.status = ""
        self.busy = threading.Lock()

    def close(self):
        if self.process.is_alive():
            self.process.terminate()
        self.process.join()
        with self.busy:
            self.pipe.close()
        self.handle.close()
        self.folder.cleanup()

    def call(self, cmd, data, body):
        if not self.busy.acquire(False):
            raise ValueError("Busy")
        try:
            self.status = ""
            self.pipe.send((cmd, data, body))
            while True:
                kind, payload = self.pipe.recv()
                if kind == "result":
                    return payload
                self.status = payload
        finally:
            self.busy.release()


class Host(http.server.ThreadingHTTPServer):
    session = None
    guard = threading.Lock()
    slots = threading.BoundedSemaphore(8)
    allow_reuse_address = False

    def process_request(self, request, address):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        request.settimeout(30)
        super().process_request(request, address)

    def process_request_thread(self, *args):
        try:
            super().process_request_thread(*args)
        finally:
            self.slots.release()

    def handle_error(self, *args):
        pass  # Never log request data.

    def stop(self):
        if self.session:
            self.session.close()
            self.session = None


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, status=200, mime="application/json", meta=None):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        if meta:
            self.send_header("X-Preview", json.dumps(meta))
        self.end_headers()
        self.wfile.write(data)

    def local(self):
        return (self.headers.get_all("Host") == [self.server.host] and
                self.headers.get_all("Origin", [self.server.origin]) == [self.server.origin])

    def do_GET(self):
        if self.server.desktop or not self.local():
            return self.reply({}, 403)
        name = urlsplit(self.path).path.lstrip("/") or "index.html"
        if not re.fullmatch(r"[a-zA-Z0-9_./-]+", name):
            return self.reply({}, 404)
        path = (WEB / name).resolve()
        if not path.is_relative_to(WEB) or "__pycache__" in path.parts or not path.is_file():
            return self.reply({}, 404)
        data = path.read_bytes()
        if path == WEB / "index.html" and not self.server.fallback:
            tag = f'<meta name="depdf-launch" content="{self.server.token}">'
            data = data.replace(b"<head>", b"<head>" + tag.encode(), 1)
        # Only fixed application values may reach the Content-Type header.
        mime = {
            ".html": "text/html", ".js": "text/javascript", ".css": "text/css",
            ".wasm": "application/wasm", ".json": "application/json",
            ".webmanifest": "application/manifest+json", ".png": "image/png",
            ".py": "text/plain", ".zip": "application/zip",
        }.get(path.suffix, "application/octet-stream")
        self.reply(data, mime=mime)

    def do_POST(self):
        server = self.server
        launch = self.headers.get_all("X-Launch", [])
        if (server.fallback or not self.local() or self.headers.get("Origin") != server.origin
                or len(launch) != 1 or not launch[0].isascii()
                or not secrets.compare_digest(launch[0], server.token)
                or not self.path.startswith("/api/v1/")):
            return self.reply({}, 403)
        cmd = self.path[8:]
        if ("Transfer-Encoding" in self.headers or
                any(len(self.headers.get_all(key, [])) > 1
                    for key in ("Content-Length", "X-Session", "X-File"))):
            return self.reply({}, 400)
        try:
            size = self.headers.get("Content-Length", "0")
            if not re.fullmatch("[0-9]+", size):
                return self.reply({}, 400)
            length = int(size)
            if length > (LIMIT if cmd == "put" else 1024**2):
                return self.reply({}, 413)
            body = self.rfile.read(length)
            if len(body) != length:
                return self.reply({}, 400)
            with server.guard:
                if cmd == "init":
                    if not enough_memory():
                        return self.reply({}, 503)
                    if server.session:
                        return self.reply({}, 409)
                    server.session = session = Session(server.base)
                    try:
                        if not session.pipe.poll(15) or session.pipe.recv() != ("ready", VERSION):
                            raise ValueError()
                    except Exception:
                        server.stop()
                        return self.reply({}, 503)
                    return self.reply(dict(api=1, version=VERSION, session=session.key))
                session = server.session
                if not session or session.key != self.headers.get("X-Session"):
                    return self.reply({}, 403)
                if cmd == "cancel":
                    server.stop()
                    return self.reply({})
                if cmd == "status":
                    return self.reply(dict(text=session.status, busy=session.busy.locked()))
            if cmd == "put":
                data = {"path": self.headers.get("X-File")}
            else:
                data, body = json.loads(body), None
            result, binary = session.call(cmd, data, body)
            if binary is None:
                return self.reply(result)
            self.reply(binary, mime="image/jpeg" if cmd == "preview" else "application/pdf", meta=result)
        except (ValueError, TypeError):
            self.reply({}, 400)
        except (OSError, EOFError):
            self.reply({}, 503)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=48721)
    parser.add_argument("--fallback", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--desktop", action="store_true")
    args = parser.parse_args()
    if args.check:
        with tempfile.TemporaryDirectory() as directory:
            session = Session(directory)
            try:
                if not session.pipe.poll(20) or session.pipe.recv() != ("ready", VERSION):
                    raise SystemExit("Native self-test failed")
                print("Native PyMuPDF", VERSION, "ready")
            finally:
                session.close()
        sys.exit(0)
    if args.desktop:
        # Wait for the shell to bind us to its job before creating children.
        secret = sys.stdin.readline().strip()
        if not re.fullmatch("[0-9a-f]{64}", secret):
            sys.exit(1)
    with Host(("127.0.0.1", args.port), Handler) as server:
        server.base = private_root()
        server.fallback = args.fallback
        server.host = f"127.0.0.1:{server.server_port}"
        server.origin = "http://" + server.host
        server.token = secret if args.desktop else secrets.token_hex(32)
        server.desktop = args.desktop
        if args.desktop:
            def watch_parent():
                if os.name == "nt":
                    import ctypes, msvcrt, time
                    pipe = ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
                    while ctypes.windll.kernel32.PeekNamedPipe(pipe, None, 0, None, None, None):
                        time.sleep(.2)
                else:
                    sys.stdin.buffer.read(1)
                server.shutdown()
            threading.Thread(target=watch_parent, daemon=True).start()
        print(server.origin, flush=True)
        if not args.no_browser:
            webbrowser.open(server.origin)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            with server.guard:
                server.stop()
