"""Exploratory native batch concurrency check. Keep this out of the UI path."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import os
import sys
import tempfile
from time import perf_counter

from benchmark import ROOT, Path, inputs, pdf, psutil


def process(item):
    sys.path.insert(0, str(ROOT / "www" / "engine"))
    import pdf_engine as engine
    i, path, password, folder, phrase = item
    unlocked = folder / f"{i}-unlock.pdf"
    clean = folder / f"{i}-clean.pdf"
    engine.unlock_pdf(str(path), str(unlocked), password)
    engine.clean_pdf(str(unlocked), str(clean), engine._options_from_job({"watermark": phrase}))
    for dest in (unlocked, clean):
        with pdf.open(dest) as doc:
            if doc.needs_pass or not len(doc):
                raise ValueError("Invalid export")
    mem = psutil.Process().memory_info()
    return os.getpid(), getattr(mem, "peak_wset", mem.rss)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--phrase", required=True)
    parser.add_argument("--workers", type=int, choices=[1, 2], default=2)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        tasks = [(*entry, Path(directory), args.phrase) for entry in inputs(args.input)]
        start = perf_counter()
        with ProcessPoolExecutor(args.workers) as pool:
            peaks = dict(pool.map(process, tasks))
        print(len(peaks), "workers", round(perf_counter()-start, 3), "seconds",
              round(sum(peaks.values()) / 2**20, 1), "MiB combined high water marks")
