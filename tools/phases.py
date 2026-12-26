"""Disjoint wall-clock phase counters for both Python runtimes."""
import json
import time
import pdf_engine as engine

times = {}
stack = []


def measure(owner, name, phase):
    original = getattr(owner, name)

    def timed(*args, **kwargs):
        start = time.perf_counter()
        stack.append(0)
        try:
            return original(*args, **kwargs)
        finally:
            elapsed = time.perf_counter() - start
            times[phase] = times.get(phase, 0) + elapsed - stack.pop()
            if stack:
                stack[-1] += elapsed

    setattr(owner, name, timed)


for method, label in [
    ("_collect_image_inventory", "inventory"),
    ("_clean_page_content", "pages"),
    ("_strip_image_metadata", "metadata"),
    ("_strip_pdf_history", "history_scan"),
    ("_save_history_free", "export_checks"),
]:
    measure(engine, method, label)
measure(engine.fitz.Document, "scrub", "scrub")
measure(engine.fitz.Document, "save", "rewrite")
