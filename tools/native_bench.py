"""Line-oriented child for benchmark.py. Never log requests."""
import json
from pathlib import Path
import sys
import tempfile
from time import perf_counter as now

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "www" / "engine"))
from phases import engine, times


def send(**values):
    print(json.dumps(values), flush=True)


def main():
    process = psutil.Process()
    send(version=engine.fitz.VersionBind, python=sys.version)
    with tempfile.TemporaryDirectory() as folder:
        for line in sys.stdin:
            request = json.loads(line)
            job = request["job"]
            for key in ("input", "output"):
                job[key] = Path(folder, Path(job[key]).name).as_posix()
            src, dst = Path(job["input"]), Path(job["output"])
            start = now()
            if request["source"]:
                src.write_bytes(Path(request["source"]).read_bytes())
            put = now() - start
            times.clear()
            start = now()
            report = json.loads(engine.run_job(json.dumps(job)))["report"]
            elapsed = now() - start
            start = now()
            content = dst.read_bytes()
            src.unlink()
            if job["kind"] == "clean":
                dst.unlink()
            get = now() - start
            start = now()
            with open(request["dest"], "xb") as output:
                output.write(content)
            save = now() - start
            mem = process.memory_info()
            send(put=put, process=elapsed, get=get, save=save, report=report,
                 peak=getattr(mem, "peak_wset", mem.rss), phases=times)


if __name__ == "__main__":
    main()
