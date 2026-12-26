"""Exercise cancellation inside the staged export and abandoned-session cleanup."""
from concurrent.futures import ThreadPoolExecutor
import http.client
import os
import threading
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "windows"))
import host

real_worker = host.worker


def slow_save(pipe, folder):
    original = pymupdf.Document.save

    def save(self, filename, **kwargs):
        original(self, filename, **kwargs)
        if str(filename).endswith("checked-export.pdf"):
            pipe.send(("status", "staged"))
            time.sleep(60)

    pymupdf.Document.save = save
    real_worker(pipe, folder)


class WindowsTests(unittest.TestCase):
    def test_cancel_staged_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(host, "worker", slow_save):
                session = host.Session(tmp)
            try:
                self.assertEqual(session.pipe.recv(), ("ready", host.VERSION))
                with pymupdf.open() as doc:
                    doc.new_page()
                    content = doc.tobytes()
                src, dst = "a"*32, "b"*32
                session.call("put", {"path":src}, content)
                session.call("put", {"path":dst}, content)
                with ThreadPoolExecutor(1) as pool:
                    job = dict(kind="clean", input=src, output=dst, options={})
                    pending = pool.submit(session.call, "job", {"job":job}, None)
                    deadline = time.monotonic() + 20
                    while session.status != "staged" and time.monotonic() < deadline and not pending.done():
                        time.sleep(.02)
                    folder = Path(session.folder.name)
                    self.assertEqual(session.status, "staged")
                    self.assertEqual((folder / host.file_id(dst)).read_bytes(), content)
                    session.close()
                    self.assertFalse(folder.exists())
                    with self.assertRaises((OSError, EOFError)):
                        pending.result(timeout=5)
            finally:
                if session.process.is_alive():
                    session.close()

    def test_recovery(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, LOCALAPPDATA=tmp):
            folder = host.private_root() / "session-12345678"
            folder.mkdir()
            with host.lock_file(folder / ".lock"):
                host.private_root()
                self.assertTrue(folder.exists())
            host.private_root()
            self.assertFalse(folder.exists())

    def test_low_memory_and_origin(self):
        with host.Host(("127.0.0.1", 0), host.Handler) as server:
            server.host = f"127.0.0.1:{server.server_port}"
            server.origin = "http://" + server.host
            server.token = "fixture"
            server.fallback = False
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                def probe(**override):
                    headers = {"Origin":server.origin, "X-Launch":server.token, **override}
                    conn = http.client.HTTPConnection(server.host, timeout=5)
                    conn.request("POST", "/api/v1/init", headers=headers)
                    response = conn.getresponse()
                    response.read()
                    conn.close()
                    return response.status
                with patch.object(host, "enough_memory", return_value=False):
                    self.assertEqual(probe(), 503)
                    self.assertEqual(probe(Origin="https://example.com"), 403)
                    self.assertEqual(probe(Host="example.com"), 403)
                    self.assertEqual(probe(**{"X-Launch":"invalid"}), 403)
                    self.assertEqual(probe(**{"X-Launch":"é"}), 403)
                    self.assertEqual(probe(**{"Content-Length":"+0"}), 400)
                    self.assertEqual(probe(**{"Transfer-Encoding":"identity"}), 400)
                    self.assertEqual(probe(**{"Content-Length":"1048577"}), 413)
                    self.assertEqual(probe(**{"origin":server.origin}), 403)
                    self.assertIsNone(server.session)
            finally:
                server.shutdown()
                thread.join()

    def test_paths(self):
        for name in ("../original", r"C:\source.pdf", "/in/document.pdf", "", None):
            with self.assertRaises(ValueError):
                host.file_id(name)


if __name__ == "__main__":
    unittest.main()
