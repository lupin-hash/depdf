"""End-to-end benchmark smoke test with generated, non-private inputs."""
import argparse
import json
from pathlib import Path
import secrets
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from benchmark import pdf, run
from summarize import compare

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root / "Pass").mkdir()
    lines = []
    for i in (1, 2, 4, 7, 14):
        name = f"{i}.Example"
        pw = secrets.token_hex(8)
        lines.append(f"{name} - {pw}")
        with pdf.open() as doc:
            page = doc.new_page()
            page.insert_text((60, 80), "Example label")
            page.insert_text((60, 120), "Keep these words")
            page.insert_text((60, 180), "Searchable OCR", render_mode=3)
            page.add_text_annot((200, 200), "Note")
            page.insert_link(dict(kind=pdf.LINK_URI, uri="https://example.org/",
                                  **{"from": pdf.Rect(60, 110, 120, 124)}))
            doc.set_metadata({"author": "Example"})
            doc.save(root / f"{name}.pdf", encryption=pdf.PDF_ENCRYPT_AES_256,
                     owner_pw=secrets.token_hex(16), user_pw=pw)
    (root / "Pass" / "fixtures.txt").write_text("\n".join(lines))
    output = root / "run"
    run(argparse.Namespace(input=root, output=output, repeat=1, phrase="Example label"))
    results = json.loads((output / "results.json").read_text())
    assert results["originals_unchanged"] and len(results["runs"]) == 30
    compare(output, results, root, "Example label")
    for path in output.glob("*clean.pdf"):
        with pdf.open(path) as doc:
            text = doc[0].get_text()
            assert "Example label" not in text and "Keep these words" in text and "Searchable OCR" in text
