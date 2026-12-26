"""Offline DePDF comparison. Only anonymous measurements go into results.json."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from time import perf_counter as now

import psutil
import pymupdf as pdf

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def digest(data):
    return hashlib.sha256(data).hexdigest()


def inputs(folder):
    import re
    def title(s):
        return re.sub("[^a-z0-9]", "", s.lower())
    entries = [line.rsplit(" - ", 1) for file in (folder / "Pass").glob("*.txt")
               for line in file.read_text(encoding="utf-8-sig").splitlines() if " - " in line]
    for i in [1, 2, 4, 7, 14]:
        path = sorted(folder.glob(f"{i}.*.pdf"))[0]
        matches = [pw.strip() for name, pw in entries
                   if name.startswith(f"{i}.") and title(path.stem).startswith(title(name))]
        if len(matches) != 1:
            raise ValueError(f"Expected one title match for {i}")
        yield i, path, matches[0]


def run(args):
    folder = args.output.resolve()
    if folder.is_relative_to(ROOT):
        raise ValueError("Output must be outside the repository")
    folder.mkdir()
    docs = list(inputs(args.input.resolve()))
    data = dict(os=platform.platform(), cpu=platform.processor(), ram=psutil.virtual_memory().total,
                files={}, runs=[], batches=[], runtimes={})
    hashes = {}
    for i, path, password in docs:
        hashes[i] = digest(path.read_bytes())
        with pdf.open(path) as doc:
            if not doc.authenticate(password):
                raise ValueError(f"Authentication failed for {i}")
            data["files"][i] = dict(pages=len(doc), objects=doc.xref_length()-1, bytes=path.stat().st_size)

    def record():
        temp = folder / "current.json"
        temp.write_text(json.dumps(data, indent=2))
        temp.replace(folder / "results.json")

    for runtime in ("worker", "native"):
        start = now()
        cmd = ["node", HERE / "worker-bench.cjs"] if runtime == "worker" else [sys.executable, HERE / "native_bench.py"]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                              encoding="utf8", stderr=subprocess.DEVNULL) as child:
            info = json.loads(child.stdout.readline())
            info["startup"] = now() - start
            data["runtimes"][runtime] = info
            print(runtime, info, flush=True)
            for rep in range(args.repeat):
                for mode in ("two", "direct"):
                    start = now()
                    for i, path, password in docs:
                        source = str(path)
                        src = "/in/source.pdf"
                        for kind in (["unlock", "clean"] if mode == "two" else ["clean"]):
                            dest = folder / f"{runtime}-{rep}-{mode}-{i}-{kind}.pdf"
                            job = dict(kind=kind, input=src, output=f"/out/{kind}.pdf",
                                       password=password if source else "",
                                       options=dict(watermark=args.phrase, remove_image_watermarks=True))
                            child.stdin.write(json.dumps(dict(job=job, source=source, dest=str(dest))) + "\n")
                            child.stdin.flush()
                            row = json.loads(child.stdout.readline())
                            report = row.pop("report").splitlines()[1:]
                            row.update(runtime=runtime, rep=rep, mode=mode, id=i, kind=kind,
                                       report=digest("\n".join(x for x in report if not x.startswith("Output size")).encode()))
                            check = now()
                            with pdf.open(dest) as out:
                                if out.needs_pass or len(out) != data["files"][i]["pages"]:
                                    raise ValueError("Output verification failed")
                            row["verify"] = now() - check
                            data["runs"].append(row)
                            print(runtime, rep, mode, i, kind, round(row["process"], 3), flush=True)
                            source, src = None, job["output"]
                    data["batches"].append(dict(runtime=runtime, rep=rep, mode=mode, wall=now()-start))
                    record()
    if any(digest(path.read_bytes()) != hashes[i] for i, path, _ in docs):
        raise ValueError("Input changed")
    data["originals_unchanged"] = True
    record()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--phrase", required=True)
    parser.add_argument("--repeat", type=int, default=3)
    run(parser.parse_args())
