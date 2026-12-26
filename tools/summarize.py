"""Summarize timings and compare every export to the first worker run."""
import argparse
import json
from pathlib import Path
from statistics import median

from benchmark import digest, inputs, pdf


def timings(data):
    for runtime, info in data["runtimes"].items():
        print(runtime, "startup", round(info["startup"], 3))
        for mode in ("two", "direct"):
            batches = [b for b in data["batches"] if b["runtime"] == runtime and b["mode"] == mode]
            if not batches:
                continue
            groups = [[r for r in data["runs"] if all(r[k] == b[k] for k in ("runtime", "mode", "rep"))]
                      for b in batches]

            def total(fn):
                return round(median(sum(fn(r) for r in group) for group in groups), 3)

            print(mode, len(groups), "reps", "wall", round(median(b["wall"] for b in batches), 3),
                  "peak MiB", round(max(r["peak"] for group in groups for r in group)/2**20, 1))
            for i in data["files"]:
                print(i, *[total(lambda r: r["process"] if str(r["id"]) == i and
                                 (not kind or r["kind"] == kind) else 0)
                           for kind in ("unlock", "clean", None)])
            print({k: total(lambda r: r[k]) for k in ("put", "process", "get", "save", "verify")})
            print({k: total(lambda r: r["phases"].get(k, 0))
                   for k in sorted({p for r in groups[0] for p in r["phases"]})})


def inspect(path, phrase, password=None):
    with pdf.open(path) as doc:
        if password is not None:
            if not doc.authenticate(password):
                raise ValueError("Authentication failed")
        elif (doc.needs_pass or doc.embfile_count() or doc.get_xml_metadata()
              or any(doc.xref_get_key(-1, k)[0] != "null" for k in ("Info", "Prev", "Encrypt"))):
            raise ValueError("Export validation failed")
        pages = []
        for page in doc:
            text = page.get_text()
            links = [{k: v for k, v in link.items() if k not in ("xref", "id")} for link in page.get_links()]
            notes = [(a.type, a.rect, a.info.get("content")) for a in page.annots()]
            pages.append(dict(text=digest(text.encode()), count=text.casefold().count(phrase.casefold()),
                              render=digest(page.get_pixmap(dpi=72).samples),
                              links=digest(repr(links).encode()), notes=digest(repr(notes).encode()),
                              images=len(page.get_images())))
        return pages


def compare(folder, data, sources, phrase):
    failures = 0
    for i, path, password in inputs(sources):
        original = inspect(path, phrase, password)
        baseline = inspect(folder / f"worker-0-two-{i}-clean.pdf", phrase)
        print(i, "occurrences", *[sum(p["count"] for p in pages) for pages in (original, baseline)],
              "image count changes", [n for n, (a,b) in enumerate(zip(original, baseline), 1)
                                      if a["images"] != b["images"]])
        reports = {}
        for row in data["runs"]:
            if row["id"] != i:
                continue
            name = "{runtime}-{rep}-{mode}-{id}-{kind}.pdf".format(**row)
            actual = inspect(folder / name, phrase)
            expected = original if row["kind"] == "unlock" else baseline
            differences = {k: sum(a[k] != b[k] for a, b in zip(actual, expected, strict=True))
                           for k in expected[0]}
            for key in ("links", "notes"):
                differences[key] = sum(a[key] != b[key] for a, b in zip(actual, original))
            ref = reports.setdefault((row["mode"], row["kind"]), row["report"])
            if ref != row["report"]:
                differences["report"] = 1
            if any(differences.values()):
                print(name, {k:v for k,v in differences.items() if v})
                failures += 1
    if failures:
        raise SystemExit(f"Review differences in {failures} outputs")
    print("All exports matched")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--phrase")
    args = parser.parse_args()
    data = json.loads((args.folder / "results.json").read_text())
    timings(data)
    if args.input:
        if not args.phrase:
            parser.error("--phrase required with --input")
        compare(args.folder, data, args.input, args.phrase)
