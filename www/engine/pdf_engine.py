#!/usr/bin/env python3
"""Local PDF cleaner engine (shared with the desktop tool; runs in-browser via Pyodide).

This tool edits a copy of the input file. Redactions are permanent. Use only on
PDFs you are allowed to modify, and inspect the output before relying on it.
"""
from __future__ import annotations

import os
import re
import traceback
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple

try:
    import pymupdf as fitz  # PyMuPDF (current import name)
except ImportError:
    try:
        import fitz  # PyMuPDF (legacy import name)
    except ImportError:
        fitz = None

APP_TITLE = "PDF Cleaner for Data Extraction"


@dataclass
class CleanOptions:
    remove_metadata: bool = True
    top_percent: float = 0.0
    bottom_percent: float = 0.0
    watermark_phrases: List[str] = None  # type: ignore[assignment]
    custom_text_phrases: List[str] = None  # type: ignore[assignment]
    header_phrases: List[str] = None  # type: ignore[assignment]
    footer_phrases: List[str] = None  # type: ignore[assignment]
    custom_regions: List[Tuple[float, float, float, float]] = None  # type: ignore[assignment]
    remove_image_watermarks: bool = True
    image_watermark_xrefs: List[int] = None  # type: ignore[assignment]
    remove_annotations: bool = False
    remove_links: bool = False
    remove_attachments_js: bool = False
    remove_hidden_text: bool = False
    whole_margin_lines: bool = False
    whole_watermark_lines: bool = False

    def __post_init__(self) -> None:
        if self.watermark_phrases is None:
            self.watermark_phrases = []
        if self.custom_text_phrases is None:
            self.custom_text_phrases = []
        if self.header_phrases is None:
            self.header_phrases = []
        if self.footer_phrases is None:
            self.footer_phrases = []
        if self.custom_regions is None:
            self.custom_regions = []
        if self.image_watermark_xrefs is None:
            self.image_watermark_xrefs = []


def parse_phrases(raw: str) -> List[str]:
    """Parse literal watermark phrases separated by semicolons or newlines."""
    phrases = [item.strip() for item in re.split(r"[;\n]+", raw) if item.strip()]
    # Keep unique phrases but preserve the user's order.
    return list(dict.fromkeys(phrases))


def parse_regions(raw: str) -> List[Tuple[float, float, float, float]]:
    """Parse x0,y0,x1,y1 rectangles using page percentages from top-left."""
    regions: List[Tuple[float, float, float, float]] = []
    for index, item in enumerate([part.strip() for part in raw.split(";") if part.strip()], 1):
        try:
            values = [float(value.strip()) for value in item.split(",")]
        except ValueError as exc:
            raise ValueError(
                f"Custom area {index} must contain four numbers, like 10,20,90,40."
            ) from exc
        if len(values) != 4:
            raise ValueError(
                f"Custom area {index} must contain four numbers, like 10,20,90,40."
            )
        x0, y0, x1, y1 = values
        if not all(0 <= v <= 100 for v in values):
            raise ValueError(f"Custom area {index}: each percentage must be between 0 and 100.")
        if x0 >= x1 or y0 >= y1:
            raise ValueError(f"Custom area {index}: x0 must be less than x1 and y0 less than y1.")
        regions.append((x0, y0, x1, y1))
    return regions


def parse_image_xrefs(raw: str) -> List[int]:
    """Parse manually selected PDF image object IDs, separated by comma/semicolon/newline."""
    values: List[int] = []
    for item in re.split(r"[;,\n]+", raw):
        item = item.strip()
        if not item:
            continue
        if not item.isdigit() or int(item) <= 0:
            raise ValueError(f"Image XRef ID {item!r} must be a positive whole number.")
        values.append(int(item))
    return list(dict.fromkeys(values))


def _image_soft_mask_xref(doc, image_xref: int) -> int:
    """Return the soft-mask image XRef used by an image object, if available."""
    try:
        kind, value = doc.xref_get_key(image_xref, "SMask")
        if kind == "xref":
            match = re.match(r"\s*(\d+)\s+\d+\s+R", value)
            if match:
                return int(match.group(1))
    except Exception:
        pass
    return 0


def _soft_mask_mean_opacity(doc, image_xref: int) -> Optional[float]:
    """Estimate alpha-mask opacity (0-255), sampling at most about 50k pixels."""
    mask_xref = _image_soft_mask_xref(doc, image_xref)
    if not mask_xref:
        return None
    pix = None
    try:
        pix = fitz.Pixmap(doc, mask_xref)
        samples = pix.samples
        if not samples:
            return None
        stride = max(1, len(samples) // 50000)
        sampled = samples[::stride]
        return sum(sampled) / len(sampled)
    except Exception:
        return None
    finally:
        pix = None


def _page_image_info(page):
    """Resolve placements by MuPDF image identity without decoding full pixel buffers."""
    try:
        # Keep the text page alive while comparing its images with the resource
        # cache. Never retain native addresses across pages or document edits.
        tp = page.get_textpage(flags=fitz.TEXT_PRESERVE_IMAGES)
        infos = tp.extractIMGINFO()
        if not infos:
            return []
        mu = fitz.mupdf
        pdf = fitz._as_pdf_document(page.parent)
        by_image = {}
        for resource in page.get_images():
            xref = resource[0]
            obj = mu.pdf_new_indirect(pdf, xref, 0)
            image = mu.pdf_load_image(pdf, obj)
            by_image[image.m_internal_value()] = xref
        placements = {}
        for index, block in enumerate(tp.this):
            if block.m_internal.type == mu.FZ_STEXT_BLOCK_IMAGE:
                image = block.i_image()
                matched_xref = by_image.get(image.m_internal_value())
                if not matched_xref:
                    break  # Inline image or cache miss. Use the public resolver.
                # extractIMGINFO numbers blocks including intervening text.
                placements[index] = matched_xref
        else:
            for info in infos:
                info["xref"] = placements[info["number"]]
            return infos
    except Exception:
        # The low-level bindings vary between PyMuPDF versions.
        pass
    return page.get_image_info(xrefs=True)


def _collect_image_inventory(doc) -> dict:
    """Collect visible image XRefs, page placements, dimensions, and mask data."""
    inventory = {}
    for page_index in range(len(doc)):
        page = doc[page_index]
        page_rect = page.rect
        page_area = max(1.0, page_rect.width * page_rect.height)
        try:
            infos = _page_image_info(page)
        except Exception:
            infos = []
        for info in infos:
            try:
                xref = int(info.get("xref") or 0)
            except (TypeError, ValueError):
                xref = 0
            if xref <= 0:
                continue
            try:
                image_rect = fitz.Rect(info.get("bbox", page_rect)) & page_rect
                coverage = max(0.0, image_rect.width * image_rect.height) / page_area
            except Exception:
                coverage = 0.0
            record = inventory.setdefault(xref, {
                "xref": xref,
                "width": int(info.get("width") or 0),
                "height": int(info.get("height") or 0),
                "has_mask": False,
                "pages": set(),
                "page_indices": set(),
                "max_coverage": 0.0,
                "mask_mean": None,
            })
            record["has_mask"] = bool(record["has_mask"] or info.get("has-mask", False))
            record["pages"].add(page_index + 1)
            record["page_indices"].add(page_index)
            record["max_coverage"] = max(record["max_coverage"], coverage)
            if (record["width"], record["height"]) == (1, 1) and coverage >= 0.6:
                record.setdefault("large_sizes", set()).add(
                    (round(image_rect.width), round(image_rect.height)))
    for xref, record in inventory.items():
        if record["has_mask"]:
            record["mask_mean"] = _soft_mask_mean_opacity(doc, xref)
            # Older exports can contain two versions of the same transparent
            # placeholder, one with an incorrectly opaque one-bit soft mask.
            if record.get("large_sizes") and doc.xref_get_key(xref, "BitsPerComponent")[1] == "1":
                try:
                    record["black_pixel"] = fitz.Pixmap(doc, xref).samples == b"\x00"
                except Exception:
                    pass
    return inventory



def _jpeg_filter_names(kind: str, value: str) -> List[str]:
    """Return the PDF image stream's filter names in their declared order."""
    if kind == "name":
        return [value.lstrip("/")]
    if kind == "array":
        return re.findall(r"/([A-Za-z0-9]+)", value)
    return []


def _strip_jpeg_metadata_segments(data: bytes):
    """Remove JPEG EXIF/XMP/IPTC/comment marker segments without re-encoding pixels.

    Returns (cleaned_bytes, removed_segment_count, valid_jpeg). Malformed or
    unsupported data is returned unchanged so image content is never guessed at.
    """
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return data, 0, False

    output = bytearray(data[:2])
    pos = 2
    removed = 0
    saw_eoi = False

    while pos < len(data):
        marker_start = pos
        if data[pos] != 0xFF:
            return data, 0, False
        while pos < len(data) and data[pos] == 0xFF:
            pos += 1
        if pos >= len(data):
            return data, 0, False

        marker = data[pos]
        marker_end = pos + 1
        if marker == 0xD9:  # End of image
            output.extend(data[marker_start:marker_end])
            output.extend(data[marker_end:])
            saw_eoi = True
            break
        if marker == 0xD8:  # A nested SOI is invalid here
            return data, 0, False
        if marker == 0x01 or 0xD0 <= marker <= 0xD7:  # Standalone markers
            output.extend(data[marker_start:marker_end])
            pos = marker_end
            continue

        if marker_end + 2 > len(data):
            return data, 0, False
        segment_length = int.from_bytes(data[marker_end:marker_end + 2], "big")
        if segment_length < 2:
            return data, 0, False
        segment_end = marker_end + segment_length
        if segment_end > len(data):
            return data, 0, False

        # APP1 carries EXIF/XMP, APP13 commonly carries IPTC/Photoshop data,
        # and COM carries free-form comments. APP2 ICC profiles are preserved.
        if marker in (0xE1, 0xED, 0xFE):
            removed += 1
        else:
            output.extend(data[marker_start:segment_end])

        pos = segment_end
        if marker == 0xDA:  # Start of scan: preserve compressed image data verbatim.
            entropy_start = pos
            while pos < len(data):
                ff = data.find(b"\xff", pos)
                if ff < 0:
                    pos = len(data)
                    break
                j = ff + 1
                while j < len(data) and data[j] == 0xFF:
                    j += 1
                if j >= len(data):
                    pos = len(data)
                    break
                code = data[j]
                if code == 0x00 or 0xD0 <= code <= 0xD7:
                    pos = j + 1  # Stuffed FF byte or restart marker
                    continue
                output.extend(data[entropy_start:ff])
                pos = ff  # Another marker follows (e.g. EOI or another scan)
                break
            else:
                output.extend(data[entropy_start:pos])

            if pos >= len(data):
                break

    if not saw_eoi:
        return data, 0, False
    return bytes(output), removed, True


def _strip_image_metadata(doc) -> dict:
    """Remove PDF image-XObject metadata and safe-to-strip JPEG metadata segments.

    The JPEG scan data is not decoded or re-encoded, so stripping marker segments
    does not reduce image quality or change its pixels. Formats requiring a
    different decoder (notably JPEG 2000) are reported instead of being rewritten.
    """
    stats = {
        "image_xrefs_scanned": 0,
        "pdf_metadata_references_removed": 0,
        "jpeg_metadata_segments_removed": 0,
        "jpeg_images_updated": 0,
        "inline_or_unresolved_image_instances": 0,
        "unsupported_image_xrefs": [],
        "failed_image_xrefs": [],
    }

    # Page image info reports xref=0 for inline images (and any image that
    # cannot be resolved to a standalone PDF object). These cannot be safely
    # rewritten as ordinary image XObjects, so count and report them.
    for page in doc:
        try:
            page_images = _page_image_info(page)
        except Exception:
            page_images = []
        for item in page_images:
            try:
                if int(item.get("xref") or 0) <= 0:
                    stats["inline_or_unresolved_image_instances"] += 1
            except (TypeError, ValueError):
                stats["inline_or_unresolved_image_instances"] += 1

    for xref in range(1, doc.xref_length()):
        try:
            if not doc.xref_is_stream(xref):
                continue
            subtype_kind, subtype_value = doc.xref_get_key(xref, "Subtype")
            if subtype_kind != "name" or subtype_value != "/Image":
                continue
            stats["image_xrefs_scanned"] += 1
        except Exception:
            continue

        try:
            metadata_kind, _ = doc.xref_get_key(xref, "Metadata")
            if metadata_kind != "null":
                doc.xref_set_key(xref, "Metadata", "null")
                stats["pdf_metadata_references_removed"] += 1
        except Exception:
            stats["failed_image_xrefs"].append(xref)

        try:
            filter_kind, filter_value = doc.xref_get_key(xref, "Filter")
            filters = _jpeg_filter_names(filter_kind, filter_value)
            if "DCTDecode" in filters:
                # Only a single, direct DCTDecode filter is safe to edit in-place.
                # Chained filters such as ASCII85Decode + DCTDecode are left intact.
                if filters != ["DCTDecode"]:
                    stats["unsupported_image_xrefs"].append(xref)
                    continue
                raw_stream = doc.xref_stream_raw(xref)
                cleaned_stream, removed_count, valid_jpeg = _strip_jpeg_metadata_segments(raw_stream or b"")
                if not valid_jpeg:
                    stats["unsupported_image_xrefs"].append(xref)
                    continue
                if removed_count:
                    # update_stream clears the stream's filter entry. Restore the
                    # original DCTDecode semantics (and any decoder parameters)
                    # immediately so the image continues to render unchanged.
                    decode_params_kind, decode_params_value = doc.xref_get_key(xref, "DecodeParms")
                    try:
                        doc.update_stream(xref, cleaned_stream, compress=False)
                        doc.xref_set_key(xref, "Filter", "/DCTDecode")
                        if decode_params_kind != "null":
                            doc.xref_set_key(xref, "DecodeParms", decode_params_value)
                    except Exception:
                        # Roll back the image stream if its filter declaration could
                        # not be restored; never leave a partially rewritten image.
                        try:
                            doc.update_stream(xref, raw_stream, compress=False)
                            doc.xref_set_key(xref, "Filter", "/DCTDecode")
                            if decode_params_kind != "null":
                                doc.xref_set_key(xref, "DecodeParms", decode_params_value)
                        except Exception:
                            pass
                        raise
                    stats["jpeg_metadata_segments_removed"] += removed_count
                    stats["jpeg_images_updated"] += 1
            elif "JPXDecode" in filters:
                # JPX/JP2 files can contain XML/UUID metadata boxes. Do not rewrite
                # their codestream without a format-aware JP2 parser.
                stats["unsupported_image_xrefs"].append(xref)
        except Exception:
            stats["failed_image_xrefs"].append(xref)

    stats["unsupported_image_xrefs"] = sorted(set(stats["unsupported_image_xrefs"]))
    stats["failed_image_xrefs"] = sorted(set(stats["failed_image_xrefs"]))
    return stats


def _likely_image_watermark_xrefs(inventory: dict) -> List[int]:
    """Find large, mostly transparent images that plausibly act as watermark layers.

    To avoid deleting normal photographs or scanned pages, this automatic mode requires
    an alpha/soft mask, a low mean mask opacity, adequate image resolution, and a large
    page placement. Other image XRefs can be targeted explicitly by the user.
    """
    candidates = []
    transparent_sizes = set()
    for item in inventory.values():
        if item.get("black_pixel") and item["mask_mean"] == 0:
            transparent_sizes.update(item["large_sizes"])
    for xref, item in inventory.items():
        width, height = item["width"], item["height"]
        mask_mean = item.get("mask_mean")
        if not item["has_mask"] or mask_mean is None:
            continue
        if (item.get("black_pixel") and mask_mean == 255 and len(item["pages"]) >= 2
                and transparent_sizes.intersection(item["large_sizes"])):
            candidates.append(int(xref))
            continue
        if width < 100 or height < 60 or width * height < 20000:
            continue
        if item["max_coverage"] < 0.12:
            continue
        if mask_mean <= 220:
            candidates.append(int(xref))
    return sorted(candidates)


def open_pdf(path: str, password: str = ""):
    """Open a PDF, authenticating first when it is password-protected."""
    if fitz is None:
        raise RuntimeError("PyMuPDF is not installed. Install dependencies using: python -m pip install -r requirements.txt")
    doc = fitz.open(path)
    if doc.needs_pass:
        if not password:
            doc.close()
            raise RuntimeError(
                "This PDF is password-protected. Enter the correct password in the 'PDF password' field."
            )
        try:
            authenticated = doc.authenticate(password)
        except Exception:
            authenticated = 0
        if not authenticated:
            doc.close()
            raise RuntimeError("The PDF password is incorrect, or the document requires a different password.")
    return doc


def text_char_count(doc) -> int:
    total = 0
    for page in doc:
        try:
            total += len(page.get_text("text"))
        except Exception:
            pass
    return total


_SEP_TOKENS = set("|Il1!\u00a6/\\")
_LOOSE_MAP = str.maketrans({"i": "l"})


def _loose_tokens(text: str) -> List[str]:
    out = []
    for tok in text.split():
        if tok in _SEP_TOKENS:
            continue
        norm = "".join(ch for ch in tok.casefold() if ch.isalnum())
        if norm:
            out.append(norm)
    return out


def _loose_key(text: str) -> str:
    """Case, spacing, symbols and digits are ignored (digits become #, i/l/1 look alike)."""
    return re.sub(r"\d", "#", text.translate(_LOOSE_MAP))


def _zone_ok(page, rect, location: str) -> bool:
    if location not in ("header", "footer"):
        return True
    # Text extraction uses unrotated coordinates. Classify in the reader's view.
    rect = rect * page.rotation_matrix
    page_rect = page.rect
    center_y = (rect.y0 + rect.y1) / 2
    if location == "header":
        return center_y <= page_rect.y0 + page_rect.height * 0.25
    if location == "footer":
        return center_y >= page_rect.y1 - page_rect.height * 0.25
    return True


def _fuzzy_zone_hits(page, phrase: str, location: str):
    """Find header/footer text that is similar to the phrase: other spacing, symbols such as |,
    upper/lower case, wrapped lines, or different numbers. Returns [(rect, matched_text)]."""
    import bisect
    import difflib
    query = _loose_key("".join(_loose_tokens(phrase)))
    if len(query) < 4:
        return []
    try:
        raw = page.get_text("words")
    except Exception:
        return []
    words = []
    for w in raw:
        try:
            rect = fitz.Rect(w[0], w[1], w[2], w[3])
            if not _zone_ok(page, rect, location):
                continue
            toks = _loose_tokens(str(w[4]))
            if not toks:
                continue
            words.append((int(w[5]), int(w[6]), int(w[7]), rect, str(w[4]), _loose_key("".join(toks))))
        except Exception:
            continue
    words.sort(key=lambda x: (x[0], x[1], x[2]))
    words = words[:400]
    if not words:
        return []
    keys = [w[5] for w in words]
    starts, pos = [], 0
    for k in keys:
        starts.append(pos)
        pos += len(k)
    joined = "".join(keys)

    spans = []  # (first_word, last_word)
    at = joined.find(query)
    while at >= 0:
        first = bisect.bisect_right(starts, at) - 1
        last = bisect.bisect_right(starts, at + len(query) - 1) - 1
        spans.append((first, last))
        at = joined.find(query, at + len(query))
    if not spans and len(query) >= 6:
        lo, hi = int(len(query) * 0.85), int(len(query) * 1.2) + 1
        cand = []
        for i in range(len(keys)):
            acc = ""
            for j in range(i, len(keys)):
                acc += keys[j]
                if len(acc) > hi:
                    break
                if len(acc) < lo:
                    continue
                sm = difflib.SequenceMatcher(None, query, acc, autojunk=False)
                if sm.real_quick_ratio() < 0.82 or sm.quick_ratio() < 0.82:
                    continue
                ratio = sm.ratio()
                if ratio >= 0.82:
                    cand.append((ratio, i, j))
        used = set()
        for ratio, i, j in sorted(cand, reverse=True):
            if any(k in used for k in range(i, j + 1)):
                continue
            used.update(range(i, j + 1))
            spans.append((i, j))
    hits = []
    for first, last in spans:
        group = None
        for idx in range(first, last + 1):
            blk, line, _, rect, text, _ = words[idx]
            if group and group[0] == (blk, line):
                group[1] |= rect
                group[2].append(text)
            else:
                if group:
                    hits.append((group[1], " ".join(group[2])))
                group = [(blk, line), fitz.Rect(rect), [text]]
        if group:
            hits.append((group[1], " ".join(group[2])))
    return hits


def _matches_line(words, query, letters):
    """Compare contiguous words within one PDF line, never across blocks or rows."""
    import difflib
    # Do not expand a short fragment, page number or punctuation to a full line.
    if letters < 4:
        return query == "".join(words)
    low, high = len(query) * .82, len(query) * 1.20
    keys = [re.sub(r"\d+", "#", word) for word in words]
    for start in range(len(keys)):
        candidate = ""
        for end in range(start, len(keys)):
            candidate += keys[end]
            if len(candidate) > high:
                break
            if candidate == query:
                return True
            if len(candidate) < low or letters < 6 or len(query) > 256:
                continue
            score = difflib.SequenceMatcher(None, query, candidate, autojunk=False)
            if score.quick_ratio() >= .86 and score.ratio() >= .86:
                return True
    return False


def _page_lines(page):
    # Retain the PDF's block and line IDs so adjacent columns stay separate.
    lines = {}
    for word in page.get_text("words"):
        lines.setdefault(word[5:7], []).append(word)
    result = []
    for group in lines.values():
        rect = fitz.Rect(min(w[0] for w in group), min(w[1] for w in group),
                         max(w[2] for w in group), max(w[3] for w in group))
        text = " ".join(w[4] for w in group)
        keys = [_normalize_phrase_text(w[4]) for w in group]
        result.append((rect, text, [k for k in keys if k]))
    return result


def _line_hits(page, lines, phrase, location):
    query = _normalize_phrase_text(phrase)
    if not query:
        return []
    letters = sum(c.isalpha() for c in query)
    if letters >= 4:
        query = re.sub(r"\d+", "#", query)
    return [(rect, text) for rect, text, words in lines
            if _zone_ok(page, rect, location)
            and _matches_line(words, query, letters)]


def phrase_hits(page, phrase: str, location: str = "any"):
    """[(rect, text_to_guard)]: exact matches first; for header/footer also similar text."""
    try:
        quads = page.search_for(phrase, quads=True)
    except Exception:
        quads = []
    hits = [(q.rect, phrase) for q in quads if _zone_ok(page, q.rect, location)]
    if hits or location == "any":
        return hits
    return _fuzzy_zone_hits(page, phrase, location)


def find_phrase_rects(page, phrase: str, location: str = "any"):
    """Phrase matches, limited to the top/bottom 25% of the page for header/footer phrases."""
    return [rect for rect, _ in phrase_hits(page, phrase, location)]


def _normalize_phrase_text(value: str) -> str:
    """Normalize phrase text for conservative matching in PDF text objects."""
    return "".join(char.casefold() for char in value if char.isalnum())


def _skip_literal_string(data: bytes, start: int) -> Tuple[bytes, int]:
    """Read and unescape one PDF literal string starting at an opening parenthesis."""
    result = bytearray()
    index = start + 1
    depth = 1
    escapes = {
        ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8,
        ord("f"): 12, ord("("): 40, ord(")"): 41, ord("\\"): 92,
    }
    while index < len(data):
        current = data[index]
        if current == 92:  # backslash escape
            index += 1
            if index >= len(data):
                break
            escaped = data[index]
            if escaped in (10, 13):  # line continuation
                if escaped == 13 and index + 1 < len(data) and data[index + 1] == 10:
                    index += 1
                index += 1
                continue
            if 48 <= escaped <= 55:  # one-to-three digit octal escape
                digits = bytearray([escaped])
                for _ in range(2):
                    if index + 1 < len(data) and 48 <= data[index + 1] <= 55:
                        index += 1
                        digits.append(data[index])
                    else:
                        break
                result.append(int(digits.decode("ascii"), 8) & 0xFF)
            else:
                result.append(escapes.get(escaped, escaped))
            index += 1
            continue
        if current == 40:  # nested opening parenthesis belongs to the string
            depth += 1
            result.append(current)
            index += 1
            continue
        if current == 41:
            depth -= 1
            index += 1
            if depth == 0:
                return bytes(result), index
            result.append(current)
            continue
        result.append(current)
        index += 1
    return bytes(result), index


# Keep names, comments and strings intact so that embedded BT / ET cannot
# become operators. Scan in native regex code instead of walking every byte.
_TEXT_TOKEN = re.compile(
    rb"%[^\r\n]*|/[^()\x00\t\n\f\r <>\[\]{}/%]*|<<"
    rb"|\(([^()\\]*)\)|(\()|<([^>]*)>"
    rb"|([^()\x00\t\n\f\r <>\[\]{}/%]+)"
)
_OPERATOR = re.compile(rb"""[A-Za-z]+|['"]""")


def _shown_text_objects(content: bytes, *, with_ranges=False):
    """Yield BT...ET bounds, displayed strings and optionally their byte ranges."""
    start = None
    pending, shown = [], []
    pending_ranges, ranges = [], []
    tokens = _TEXT_TOKEN.finditer(content)
    while (token := next(tokens, None)) is not None:
        kind = token.lastindex
        if kind == 2:
            # Nested or escaped literal. Resume only after its closing ')'.
            value, end = _skip_literal_string(content, token.start())
            tokens = _TEXT_TOKEN.finditer(content, end)
            if start is not None:
                pending.append(value)
                pending_ranges.append((token.start(), end))
        elif kind == 4:
            word = token[4]
            if word == b"BI":
                # Inline pixels can contain arbitrary operators, even a false
                # EI. Leave the remainder to MuPDF's guarded redaction path.
                return
            if word == b"BT":
                start = token.start()
                pending, shown = [], []
                pending_ranges, ranges = [], []
            elif start is not None and word == b"ET":
                if shown:
                    if with_ranges:
                        yield start, token.end(), shown, ranges
                    else:
                        yield start, token.end(), shown
                start = None
            elif pending and start is not None and _OPERATOR.fullmatch(word):
                if word in (b"Tj", b"TJ", b"'", b'"'):
                    shown.extend(pending)
                    ranges.extend(pending_ranges)
                pending = []
                pending_ranges = []
        elif start is not None and kind == 1:
            pending.append(token[1])
            pending_ranges.append(token.span())
        elif start is not None and kind == 3:
            pending_ranges.append(token.span())
            digits = b"".join(token[3].split())
            try:
                pending.append(bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode("ascii")))
            except ValueError:
                pending.append(b"")


def _text_strings_match_phrase(strings: List[bytes], targets: set) -> bool:
    """Decode each candidate once for all requested watermark phrases."""
    joined = b"".join(strings)
    for encoding in ("utf-16-be", "utf-16-le", "utf-8-sig", "cp1252", "latin-1"):
        # Dropping undecodable bytes can turn a longer word into a match.
        try:
            decoded = joined.decode(encoding)
        except UnicodeDecodeError:
            continue
        if _normalize_phrase_text(decoded) in targets:
            return True
        if len(strings) > 1:
            try:
                parts = "".join(part.decode(encoding) for part in strings)
            except UnicodeDecodeError:
                continue
            if parts != decoded and _normalize_phrase_text(parts) in targets:
                return True
    return False


def remove_standalone_watermark_text_objects(page, phrases: List[str]) -> int:
    """Remove a standalone watermark text object directly from the PDF content stream.

    This avoids drawing a redaction rectangle over a watermark, which can erase
    unrelated text underneath a rotated / diagonal watermark. Only objects whose
    displayed text is exactly one of the requested watermark phrases are removed.
    """
    targets = {_normalize_phrase_text(phrase) for phrase in phrases}
    targets.discard("")
    if not targets:
        return 0
    try:
        content = page.read_contents()
    except Exception:
        return 0
    if not content:
        return 0

    removals: List[Tuple[int, int]] = []
    # Repeated glyph runs are common in equations. Keep the cache page-local.
    matches = {}
    removed = 0
    for _, _, shown, ranges in _shown_text_objects(content, with_ranges=True):
        key = tuple(shown)
        if key not in matches:
            matches[key] = _text_strings_match_phrase(shown, targets)
        if matches[key]:
            removals.extend(ranges)
            removed += 1

    if not removals:
        return 0

    updated = bytearray()
    cursor = 0
    for start, end in removals:
        updated.extend(content[cursor:start])
        # Font, color and other graphics state can outlive ET. Replace only
        # displayed strings, keeping operators and their argument counts intact.
        updated.extend(b"()")
        cursor = end
    updated.extend(content[cursor:])

    try:
        document = page.parent
        new_xref = document.get_new_xref()
        document.update_object(new_xref, "<<>>")
        document.update_stream(new_xref, bytes(updated))
        page.set_contents(new_xref)
        return removed
    except Exception:
        # Leave the page unchanged if its content stream cannot be safely rewritten.
        return 0


def _rect_overlaps_other_content(page, rect, phrase: str, check_graphics: bool = True) -> bool:
    """Return True if a redaction rectangle would also intersect other page content."""
    target_tokens = {_normalize_phrase_text(token) for token in re.findall(r"[\w]+", phrase, flags=re.UNICODE)}
    target_tokens.discard("")
    joined_phrase = _normalize_phrase_text(phrase)
    try:
        words = page.get_text("words")
    except Exception:
        return False
    for word in words:
        try:
            word_rect = fitz.Rect(word[0], word[1], word[2], word[3])
            word_text = str(word[4])
        except Exception:
            continue
        if not rect.intersects(word_rect):
            continue
        if word_text.strip() in _SEP_TOKENS:
            continue
        norm_word = _normalize_phrase_text(word_text)
        if not norm_word or norm_word in target_tokens or (len(norm_word) >= 3 and norm_word in joined_phrase):
            continue
        return True

    if not check_graphics:
        return False
    # A white redaction rectangle can cover artwork even when image / graphics
    # redaction modes are disabled, so avoid it when unrelated drawings or images
    # share the target's bounding box.
    try:
        for drawing in page.get_drawings():
            drawing_rect = drawing.get("rect")
            if drawing_rect and rect.intersects(fitz.Rect(drawing_rect)):
                return True
    except Exception:
        pass
    try:
        for image in page.get_image_info():
            if rect.intersects(fitz.Rect(image["bbox"])):
                return True
    except Exception:
        pass
    return False


# ---------------------------------------------------------------------------
# Hidden / tracker text detection
# ---------------------------------------------------------------------------
_TINY_FONT_PT = 2.0          # text smaller than this is not human-readable
_FLAT_RANGE = 24             # luminance spread (0-255) under which a region shows nothing


def _span_text(span) -> str:
    out = []
    for ch in span.get("chars") or []:
        try:
            out.append(chr(ch[0]) if isinstance(ch[0], int) else str(ch[0]))
        except Exception:
            pass
    return "".join(out)


def _color_luminance(color) -> float:
    try:
        if color is None:
            return 0.0
        if isinstance(color, (int, float)):
            return float(color)
        vals = list(color)
        if len(vals) == 1:
            return float(vals[0])
        if len(vals) == 3:
            return 0.299 * vals[0] + 0.587 * vals[1] + 0.114 * vals[2]
        if len(vals) == 4:  # CMYK
            c, m, y, k = vals
            return (1 - min(1, c + k)) * 0.299 + (1 - min(1, m + k)) * 0.587 + (1 - min(1, y + k)) * 0.114
    except Exception:
        pass
    return 0.0


def _region_is_flat(gray_pix, rect) -> bool:
    """True when the rendered page shows (almost) nothing inside rect, i.e. text there is not visible."""
    try:
        x0 = max(0, int(rect.x0))
        y0 = max(0, int(rect.y0))
        x1 = min(gray_pix.width, int(rect.x1) + 1)
        y1 = min(gray_pix.height, int(rect.y1) + 1)
        if x1 <= x0 or y1 <= y0:
            return True
        data = gray_pix.samples_mv
        stride = gray_pix.stride
        lo, hi = 255, 0
        for row in range(y0, y1):
            chunk = data[row * stride + x0: row * stride + x1]
            if chunk:
                lo = min(lo, min(chunk))
                hi = max(hi, max(chunk))
                if hi - lo >= _FLAT_RANGE:
                    return False
        return (hi - lo) < _FLAT_RANGE
    except Exception:
        return False


def find_hidden_text(page) -> dict:
    """Classify text spans on a page that a reader cannot see.

    Returns {"hidden": [{"rect", "text", "reason"}], "visible_rects": [Rect],
             "ocr_protected": int}.
    Reasons: outside page, fully transparent, invisible render mode, microscopic
    size, or blends into the background (e.g. white on white).
    Invisible-render-mode text on a page with no other visible text is treated as
    an OCR/searchable layer and is protected (reported, never removed).
    """
    result = {"hidden": [], "visible_rects": [], "ocr_protected": 0}
    try:
        spans = page.get_texttrace()
    except Exception:
        return result
    page_rect = page.rect
    gray = None
    gray_tried = False
    hidden = []
    visible = []
    invisible_mode = []
    for span in spans:
        text = _span_text(span)
        if not text.strip():
            continue
        try:
            rect = fitz.Rect(span["bbox"])
        except Exception:
            continue
        reason = None
        invis_mode = False
        if rect.is_empty or not rect.intersects(page_rect):
            reason = "outside page"
        elif float(span.get("opacity", 1.0)) < 0.05:
            reason = "fully transparent"
        elif span.get("type") == 3:
            reason = "invisible render mode"
            invis_mode = True
        elif float(span.get("size", 12.0)) < _TINY_FONT_PT:
            reason = "microscopic size"
        elif _color_luminance(span.get("color")) > 0.8:
            if not gray_tried:
                gray_tried = True
                try:
                    gray = page.get_pixmap(matrix=fitz.Matrix(1, 1), colorspace=fitz.csGRAY, alpha=False)
                except Exception:
                    gray = None
            if gray is not None and _region_is_flat(gray, rect):
                reason = "same color as background"
        if reason:
            item = {"rect": rect, "text": text, "reason": reason}
            hidden.append(item)
            if invis_mode:
                invisible_mode.append(item)
        else:
            visible.append(rect)
    # OCR / searchable-text layer protection.
    if invisible_mode and not visible:
        protected = {id(i) for i in invisible_mode}
        result["ocr_protected"] = len(invisible_mode)
        hidden = [h for h in hidden if id(h) not in protected]
    result["hidden"] = hidden
    result["visible_rects"] = visible
    return result


def _overlaps_visible(rect, visible_rects) -> bool:
    probe = fitz.Rect(rect)
    probe.x0 += probe.width * 0.05
    probe.x1 -= probe.width * 0.05
    probe.y0 += probe.height * 0.15
    probe.y1 -= probe.height * 0.15
    if probe.is_empty:
        probe = fitz.Rect(rect)
    return any(probe.intersects(v) for v in visible_rects)


def remove_hidden_text(page) -> Tuple[int, int, int]:
    """Remove hidden/tracker text from one page.

    Returns (removed, skipped_overlapping_visible_text, ocr_layer_spans_kept).
    Strategy: delete standalone text objects directly from the content stream
    (no collateral damage); then redact what remains, but never where it would
    also touch visible text.
    """
    info = find_hidden_text(page)
    hidden = info["hidden"]
    ocr_kept = info["ocr_protected"]
    if not hidden:
        return 0, 0, ocr_kept
    visible_norm = {_normalize_phrase_text(_text_of_rect(page, r)) for r in info["visible_rects"]}
    visible_norm.discard("")
    removed = 0

    # Pass 1: exact standalone text objects (skip phrases that also appear as visible text).
    phrases = []
    for item in hidden:
        norm = _normalize_phrase_text(item["text"])
        if len(norm) >= 3 and norm not in visible_norm:
            phrases.append(item["text"])
    if phrases:
        removed += remove_standalone_watermark_text_objects(page, list(dict.fromkeys(phrases)))

    # Pass 2: whatever is still hidden gets redacted if that cannot hit visible text.
    info = find_hidden_text(page)
    skipped = 0
    added = 0
    for item in info["hidden"]:
        if item["reason"] != "outside page" and _overlaps_visible(item["rect"], info["visible_rects"]):
            skipped += 1
            continue
        try:
            page.add_redact_annot(item["rect"], fill=False, cross_out=False)
            added += 1
        except Exception:
            pass
    if added:
        try:
            page.apply_redactions(images=0, graphics=0, text=0)
            removed += added
        except Exception:
            pass
    return removed, skipped, max(ocr_kept, info["ocr_protected"])


def _text_of_rect(page, rect) -> str:
    try:
        return page.get_text("text", clip=rect)
    except Exception:
        return ""


def count_hidden_text(doc, status: Optional[Callable[[str], None]] = None) -> Tuple[int, int, dict]:
    """(hidden span count, OCR-protected span count, {reason: count}) across the document."""
    total = 0
    ocr = 0
    reasons: dict = {}
    pages = len(doc)
    for page_no, page in enumerate(doc, start=1):
        if status and (page_no % 3 == 0 or page_no == pages):
            status(f"Checking hidden text, page {page_no} of {pages}...")
        info = find_hidden_text(page)
        ocr += info["ocr_protected"]
        for item in info["hidden"]:
            total += 1
            reasons[item["reason"]] = reasons.get(item["reason"], 0) + 1
    return total, ocr, reasons


def analyze_pdf(
    path: str,
    phrases: List[str],
    password: str = "",
    header_phrases: Optional[List[str]] = None,
    footer_phrases: Optional[List[str]] = None,
    status: Optional[Callable[[str], None]] = None,
    whole_margin_lines: bool = False,
    whole_watermark_lines: bool = False,
) -> str:
    doc = open_pdf(path, password)
    try:
        pages = len(doc)
        if status:
            status(f"Scanning page 1 of {pages}...")
        chars = text_char_count(doc)
        annotations = 0
        links = 0
        for page_no, page in enumerate(doc, start=1):
            if status and (page_no % 3 == 0 or page_no == pages):
                status(f"Scanning page {page_no} of {pages}...")
            try:
                annotations += sum(1 for _ in (page.annots() or []))
            except Exception:
                pass
            try:
                links += len(page.get_links())
            except Exception:
                pass
        try:
            attachments = doc.embfile_count()
        except Exception:
            attachments = 0
        metadata = doc.metadata or {}
        metadata_items = [
            f"{key}={value}" for key, value in metadata.items()
            if value and key not in ("format", "encryption")
        ]
        xmp = "present"
        try:
            if not doc.get_xml_metadata():
                xmp = "not found"
        except Exception:
            xmp = "unknown"
        phrase_lines = []
        phrase_groups = [
            ("Watermark (anywhere)", phrases or [], "any"),
            ("Header (top 25% only)", header_phrases or [], "header"),
            ("Footer (bottom 25% only)", footer_phrases or [], "footer"),
        ]
        for group_label, group_phrases, location in phrase_groups:
            for phrase in group_phrases:
                whole = whole_watermark_lines if location == "any" else whole_margin_lines
                if whole:
                    found = sum(len(_line_hits(page, _page_lines(page), phrase, location)) for page in doc)
                else:
                    found = sum(len(find_phrase_rects(page, phrase, location)) for page in doc)
                phrase_lines.append(f"  • {phrase!r} [{group_label}]: {found} text match(es)")
        lines = [
            f"File: {Path(path).name}",
            f"Pages: {pages}",
            f"Selectable text characters: {chars:,}",
            f"Annotations/stamps: {annotations}",
            f"Hyperlinks: {links}",
            f"Embedded attachments: {attachments}",
            f"XMP metadata: {xmp}",
            f"Standard metadata fields with values: {len(metadata_items)}",
        ]
        if phrase_lines:
            lines.extend(["Configured text phrase scan:", *phrase_lines])
        hidden_total, hidden_ocr, hidden_reasons = count_hidden_text(doc, status)
        lines.append(f"Hidden/tracker text spans: {hidden_total}")
        if hidden_reasons:
            lines.append("  " + ", ".join(f"{n} {r}" for r, n in sorted(hidden_reasons.items())))
        if hidden_ocr:
            lines.append(f"  {hidden_ocr} invisible OCR/search-layer span(s) detected; these are always kept.")

        image_inventory = _collect_image_inventory(doc)
        likely_xrefs = set(_likely_image_watermark_xrefs(image_inventory))
        lines.extend([
            "",
            "Visible image-object inventory (XRef IDs can be entered for manual image-watermark removal):",
        ])
        if not image_inventory:
            lines.append("  No visible image objects with removable XRefs were found.")
        else:
            for xref, item in sorted(image_inventory.items())[:35]:
                pages_label = ",".join(str(p) for p in sorted(item["pages"]))
                mask_label = "yes" if item["has_mask"] else "no"
                mask_mean = item.get("mask_mean")
                mask_label += f", mean opacity {mask_mean:.1f}/255" if mask_mean is not None else ""
                coverage = item["max_coverage"] * 100.0
                marker = " [likely transparent watermark]" if xref in likely_xrefs else ""
                lines.append(
                    f"  XRef {xref}: {item['width']}x{item['height']} px; page(s) {pages_label}; "
                    f"alpha mask={mask_label}; largest placement={coverage:.0f}% of page{marker}"
                )
            if len(image_inventory) > 35:
                lines.append(f"  ... {len(image_inventory) - 35} more image XRef(s) omitted from this report.")
            lines.append(
                "  Automatic image-watermark removal targets large, mostly transparent image objects only. "
                "Use explicit XRef IDs for other image watermarks after identifying them."
            )

        if chars < max(30, pages * 10):
            lines.extend([
                "",
                "Heads-up: very little selectable text was found. This may be a scanned/image-only PDF;",
                "cleanup alone will not make it searchable. OCR would be needed for text extraction.",
            ])
        return "\n".join(lines)
    finally:
        doc.close()


def preview_cleanup(path, options, password="", status=None):
    """Describe detected items and text affected by the same page rules as Clean PDF.

    This document is never saved. Original file bytes and viewer contents stay intact.
    Text snippets contain affected original words, including partially redacted words.
    """
    if not (0 <= options.top_percent < 100 and 0 <= options.bottom_percent < 100) or options.top_percent + options.bottom_percent >= 100:
        raise ValueError("Header/footer bands must cover less than the whole page.")
    doc = open_pdf(path, password)
    text_enabled = bool(options.top_percent or options.bottom_percent or options.custom_regions or
                        options.watermark_phrases or options.custom_text_phrases or options.header_phrases or options.footer_phrases or options.remove_hidden_text)
    flags = {"text": text_enabled, "annotations": options.remove_annotations, "links": options.remove_links,
             "attachments": True, "metadata": True,
             "hidden": options.remove_hidden_text, "images": bool(options.remove_image_watermarks or options.image_watermark_xrefs)}
    details = {key: {"enabled": enabled, "items": [], "total": 0} for key, enabled in flags.items()}
    details["history"] = {"enabled": True, "total": 0, "items": [
        {"text": "Earlier saved revisions found." if doc.xref_get_key(-1, "Prev")[0] != "null" else "No earlier save chain detected. A fresh output file will still be written."},
        {"text": "Export removes document properties, private editing records, old thumbnails, and embedded files that might contain earlier copies."},
        {"text": "This applies to the exported PDF only. The original file and device or cloud backups are not deleted."},
    ]}
    details["pages"] = {"enabled": None, "items": [], "total": len(doc)}
    details["hidden"]["ocr_kept"] = 0
    details["text"]["protected_matches"] = 0
    try:
        for key, value in (doc.metadata or {}).items():
            if value and key not in ("format", "encryption"):
                labels = {"title": "Title", "author": "Author", "subject": "Subject", "keywords": "Keywords",
                          "creator": "Created with", "producer": "PDF software", "creationDate": "Created on", "modDate": "Last changed"}
                details["metadata"]["items"].append({"text": labels.get(key, key) + ": " + str(value)})
        if doc.get_xml_metadata():
            details["metadata"]["items"].append({"text": "Additional document properties"})
        for i in range(doc.embfile_count()):
            info = doc.embfile_info(i)
            details["attachments"]["items"].append({"text": str(info.get("filename") or info.get("name") or "Embedded file")})
        for number, page in enumerate(doc, 1):
            details["pages"]["items"].append({"page": number, "text": "This page is included in the analysis. Cleanup does not delete the page."})
            for annotation in page.annots() or []:
                info = annotation.info or {}
                text = info.get("content") or info.get("title") or "No written note"
                details["annotations"]["items"].append({"page": number, "text": annotation.type[1] + ": " + text})
            for link in page.get_links():
                target = link.get("uri") or link.get("file")
                if not target:
                    destination = link.get("page", -1)
                    target = "Jump to page " + str(destination + 1) if destination >= 0 else "Document link action"
                details["links"]["items"].append({"page": number, "text": str(target)})
            hidden = find_hidden_text(page)
            details["hidden"]["ocr_kept"] += hidden["ocr_protected"]
            reason_labels = {"outside page": "Outside the visible page", "fully transparent": "Fully transparent",
                             "invisible render mode": "Invisible text", "microscopic size": "Extremely small text",
                             "same color as background": "Same color as the background"}
            for item in hidden["hidden"]:
                details["hidden"]["items"].append({"page": number, "text": item["text"], "reason": reason_labels.get(item["reason"], item["reason"])})
        inventory, removed, missing, failed = _remove_image_layers(doc, options)
        for xref, item in sorted(inventory.items()):
            details["images"]["items"].append({"text": "Image " + str(xref), "reason": "Pages " + ", ".join(map(str, sorted(item["pages"]))), "will_remove": xref in removed})
        details["images"]["unavailable"] = len(missing) + len(failed)
        for number, page in enumerate(doc, 1):
            if not text_enabled:
                continue
            if status:
                status(f"Previewing cleanup on page {number} of {len(doc)}...")
            before = page.get_text("words", sort=True)
            counts = _clean_page_content(page, options)
            details["text"]["protected_matches"] += counts["skipped_watermark_matches"] + counts["skipped_header_matches"] + counts["skipped_footer_matches"] + counts["hidden_skipped"]
            def word_key(word):
                return (word[4], *(round(v, 3) for v in word[:4]))
            remaining = Counter(word_key(word) for word in page.get_text("words", sort=True))
            affected = []
            for word in before:
                key = word_key(word)
                if remaining[key]:
                    remaining[key] -= 1
                else:
                    affected.append(word)
            if affected:
                lines, previous = [], None
                for word in affected:
                    line = (word[5], word[6])
                    if line != previous:
                        lines.append(word[4])
                    else:
                        lines[-1] += " " + word[4]
                    previous = line
                details["text"]["items"].append({"page": number, "text": "\n".join(lines), "words": len(affected)})
                details["text"]["total"] += len(affected)
        for key, group in details.items():
            if key not in ("text", "pages"):
                group["total"] = len(group["items"])
        return details
    finally:
        doc.close()


def _page_region(page, region: Tuple[float, float, float, float]):
    x0p, y0p, x1p, y1p = region
    r = page.rect
    return fitz.Rect(
        r.x0 + r.width * x0p / 100.0,
        r.y0 + r.height * y0p / 100.0,
        r.x0 + r.width * x1p / 100.0,
        r.y0 + r.height * y1p / 100.0,
    )


def _remove_image_layers(doc, options):
    image_inventory = (
        _collect_image_inventory(doc)
        if (options.remove_image_watermarks or options.image_watermark_xrefs) else {}
    )
    automatic_image_xrefs = (
        _likely_image_watermark_xrefs(image_inventory)
        if options.remove_image_watermarks else []
    )
    requested_image_xrefs = set(options.image_watermark_xrefs or [])
    target_image_xrefs = sorted(set(automatic_image_xrefs) | requested_image_xrefs)
    missing_image_xrefs = sorted(xref for xref in requested_image_xrefs if xref not in image_inventory)
    removed_image_xrefs: List[int] = []
    failed_image_xrefs: List[int] = []
    for image_xref in target_image_xrefs:
        item = image_inventory.get(image_xref)
        if item is None:
            continue
        try:
            # Keep every /Do reference valid without encoding a replacement
            # pixel whose alpha mask can turn opaque on a later PDF rewrite.
            doc.update_object(image_xref, "<< /Type /XObject /Subtype /Form /BBox [0 0 1 1] /Resources <<>> >>")
            doc.update_stream(image_xref, b"q Q")
            removed_image_xrefs.append(image_xref)
        except Exception:
            failed_image_xrefs.append(image_xref)

    return image_inventory, removed_image_xrefs, missing_image_xrefs, failed_image_xrefs


def _clean_page_content(page, options):
    """Shared page cleanup for the saved output and the in-memory analysis preview."""
    redacted_phrase_matches = 0
    redacted_header_matches = 0
    redacted_footer_matches = 0
    redacted_area_pages = 0
    watermark_objects_removed = 0
    skipped_watermark_matches = 0
    skipped_header_matches = 0
    skipped_footer_matches = 0
    hidden_removed = 0
    hidden_skipped = 0
    hidden_ocr_kept = 0
    if options.remove_hidden_text:
        h_removed, h_skipped, h_ocr = remove_hidden_text(page)
        hidden_removed += h_removed
        hidden_skipped += h_skipped
        hidden_ocr_kept += h_ocr
    # Prefer deleting a standalone watermark text object from the page stream.
    # This removes the watermark without redacting a rectangle over body text.
    if options.watermark_phrases:
        targets = options.watermark_phrases
        if options.whole_watermark_lines:
            original_lines = _page_lines(page)
            targets = [text for phrase in targets
                       for _, text in _line_hits(page, original_lines, phrase, "any")]
        watermark_objects_removed += remove_standalone_watermark_text_objects(page, targets)

    # If a phrase is still present, only use rectangle-based redaction when
    # its rectangle does not intersect other selectable text. This prevents a
    # diagonal watermark's large bounding box from deleting document content.
    phrase_jobs = (
        [("watermark", phrase, "any") for phrase in options.watermark_phrases]
        + [("header", phrase, "header") for phrase in options.header_phrases]
        + [("footer", phrase, "footer") for phrase in options.footer_phrases]
        + [("custom", phrase, "any") for phrase in options.custom_text_phrases]
    )
    matched_rects = {}
    skipped_here = set()
    lines = None
    for category, phrase, location in phrase_jobs:
        whole = (options.whole_watermark_lines if category == "watermark" else
                 options.whole_margin_lines and category in ("header", "footer"))
        if whole:
            if lines is None:
                lines = _page_lines(page)
            hits = _line_hits(page, lines, phrase, location)
        elif category == "custom":
            hits = _fuzzy_zone_hits(page, phrase, location)
        else:
            hits = phrase_hits(page, phrase, location)
        for rect, guard_text in hits:
            key = tuple(round(value, 2) for value in (rect.x0, rect.y0, rect.x1, rect.y1))
            # Another line may contain the same words. Protect it by geometry too.
            overlap = whole and any(other is not rect and rect.intersects(other) for other, _, _ in lines)
            if overlap or _rect_overlaps_other_content(page, rect, guard_text, check_graphics=(category == "watermark")):
                skip_key = (category, key)
                if skip_key not in skipped_here:
                    skipped_here.add(skip_key)
                    if category in ("watermark", "custom"):
                        skipped_watermark_matches += 1
                    elif category == "header":
                        skipped_header_matches += 1
                    else:
                        skipped_footer_matches += 1
                continue
            if key not in matched_rects:
                matched_rects[key] = (rect, set())
            matched_rects[key][1].add(category)

    phrase_matches_on_page = 0
    page_watermark_matches = 0
    page_header_matches = 0
    page_footer_matches = 0
    # Phrase matches remove text only. Keep the redaction transparent so the
    # page background and any artwork beneath the text remain visible.
    for rect, categories in matched_rects.values():
        try:
            page.add_redact_annot(rect, fill=False, cross_out=False)
            phrase_matches_on_page += 1
            if "watermark" in categories:
                page_watermark_matches += 1
            if "header" in categories:
                page_header_matches += 1
            if "footer" in categories:
                page_footer_matches += 1
        except Exception:
            pass
    if phrase_matches_on_page:
        page.apply_redactions(images=0, graphics=0, text=0)
        redacted_phrase_matches += page_watermark_matches
        redacted_header_matches += page_header_matches
        redacted_footer_matches += page_footer_matches

    # Then remove selected bands/areas, including overlapping image and vector
    # artwork, so image/vector watermarks can be removed when the user selects
    # an appropriate custom region. This is intentionally destructive in-area.
    area_rects = []
    page_rect = page.rect
    if options.top_percent > 0:
        area_rects.append(fitz.Rect(
            page_rect.x0, page_rect.y0, page_rect.x1,
            page_rect.y0 + page_rect.height * options.top_percent / 100.0,
        ))
    if options.bottom_percent > 0:
        area_rects.append(fitz.Rect(
            page_rect.x0,
            page_rect.y1 - page_rect.height * options.bottom_percent / 100.0,
            page_rect.x1,
            page_rect.y1,
        ))
    for region in options.custom_regions:
        area_rects.append(_page_region(page, region))
    for rect in area_rects:
        try:
            page.add_redact_annot(rect, fill=(1, 1, 1), cross_out=False)
        except Exception:
            pass
    if area_rects:
        page.apply_redactions(images=2, graphics=2, text=0)
        redacted_area_pages += 1

    return {
        "redacted_phrase_matches": redacted_phrase_matches,
        "redacted_header_matches": redacted_header_matches,
        "redacted_footer_matches": redacted_footer_matches,
        "redacted_area_pages": redacted_area_pages,
        "watermark_objects_removed": watermark_objects_removed,
        "skipped_watermark_matches": skipped_watermark_matches,
        "skipped_header_matches": skipped_header_matches,
        "skipped_footer_matches": skipped_footer_matches,
        "hidden_removed": hidden_removed,
        "hidden_skipped": hidden_skipped,
        "hidden_ocr_kept": hidden_ocr_kept,
    }


# Known application editing records / associated source files can keep old data
# reachable even after a non-incremental save. Clear those links before collecting
# unreachable objects. Do not remove current page text, links or form values.
_HISTORY_KEYS = {"PieceInfo", "Metadata", "LastModified", "CreationDate", "ModDate", "AF", "Thumb"}
_HISTORY_NAME = re.compile(r"#|/(?:FT|" + "|".join(sorted(_HISTORY_KEYS)) + ")")


def _history_objects(doc):
    """Skip dictionary expansion only for plain structure tags without history keys."""
    for xref in range(1, doc.xref_length()):
        # Tagged documents can have a structure element per word. Reading all
        # keys separately is costly in WebAssembly. Fall back on escaped names,
        # indirect types or any potentially relevant key, including /FT.
        obj = doc.xref_object(xref, compressed=True)
        if (obj.startswith("<</Type/StructElem/") and not _HISTORY_NAME.search(obj)):
            continue
        yield xref, set(doc.xref_get_keys(xref))


def _strip_pdf_history(doc, reset_id=True):
    """Remove revision-related records and embedded copies from the output only."""
    doc.scrub(
        attached_files=True, embedded_files=True, javascript=True,
        metadata=True, xml_metadata=True, thumbnails=True,
        clean_pages=False, hidden_text=False, redactions=False, redact_images=0,
        remove_links=False, reset_fields=False, reset_responses=False,
    )
    catalog = doc.pdf_catalog()
    for key in ("Perms", "Collection", "DSS"):
        doc.xref_set_key(catalog, key, "null")
    if doc.xref_get_key(catalog, "PageMode")[1] == "/UseAttachments":
        doc.xref_set_key(catalog, "PageMode", "/UseNone")
    for xref, keys in _history_objects(doc):
        for key in keys & _HISTORY_KEYS:
            doc.xref_set_key(xref, key, "null")
        if doc.xref_get_key(xref, "Type")[1] == "/Annot":
            # Comment contents remain unless annotation removal was selected.
            # Their author/date/identifier records are provenance, not page text.
            record_keys = {"M", "NM"}
            if doc.xref_get_key(xref, "Subtype")[1] != "/Widget":
                record_keys.add("T")  # On widgets /T is the live field name.
            for key in keys & record_keys:
                doc.xref_set_key(xref, key, "null")
        if "FT" in keys and doc.xref_get_key(xref, "FT")[1] == "/Sig":
            # A signature refers to the old file bytes and cannot survive a rewrite.
            doc.xref_set_key(xref, "V", "null")
    doc.xref_set_key(-1, "Info", "null")
    if reset_id:
        doc.xref_set_key(-1, "ID", "null")


def _save_history_free(doc, destination):
    """Publish only a verified full rewrite; never expose a partial export."""
    # Level 2 still discards unreachable objects and compacts the xref table.
    # Level 3 additionally compares object pairs, quadratic on large tagged PDFs.
    garbage = 2 if doc.xref_length() > 4096 else 3
    save_args = dict(incremental=False, garbage=garbage, clean=True,
                     deflate=True, encryption=fitz.PDF_ENCRYPT_NONE,
                     no_new_id=False, preserve_metadata=False)
    encrypted_source = doc.xref_get_key(-1, "Encrypt")[0] != "null"
    with tempfile.TemporaryDirectory(prefix="depdf-history-", dir=str(Path(destination).parent)) as folder:
        staged = Path(folder) / "checked-export.pdf"
        if encrypted_source:
            # The original ID can participate in stream decryption. Preserve it
            # while producing a private decrypted rewrite; reset IDs afterward.
            _strip_pdf_history(doc, reset_id=False)
            intermediate = Path(folder) / "decrypted.pdf"
            doc.save(str(intermediate), **save_args)
            with fitz.open(str(intermediate)) as decrypted:
                _strip_pdf_history(decrypted)
                decrypted.save(str(staged), **save_args)
        else:
            _strip_pdf_history(doc)
            doc.save(str(staged), **save_args)
        with fitz.open(str(staged)) as check:
            if check.xref_get_key(-1, "Prev")[0] != "null":
                raise RuntimeError("The exported PDF still contains a previous-revision reference.")
            if check.xref_get_key(-1, "Info")[0] != "null" or check.get_xml_metadata():
                raise RuntimeError("The exported PDF still contains document metadata.")
            if check.embfile_count():
                raise RuntimeError("The exported PDF still contains embedded files.")
            for image_xref in range(1, check.xref_length()):
                try:
                    if not check.xref_is_stream(image_xref):
                        continue
                    subtype_kind, subtype_value = check.xref_get_key(image_xref, "Subtype")
                    if subtype_kind != "name" or subtype_value != "/Image":
                        continue
                    if check.xref_get_key(image_xref, "Metadata")[0] != "null":
                        raise RuntimeError("The exported PDF still contains image-level PDF metadata.")
                    filter_kind, filter_value = check.xref_get_key(image_xref, "Filter")
                    if _jpeg_filter_names(filter_kind, filter_value) == ["DCTDecode"]:
                        raw_stream = check.xref_stream_raw(image_xref)
                        _, remaining_segments, valid_jpeg = _strip_jpeg_metadata_segments(raw_stream or b"")
                        if valid_jpeg and remaining_segments:
                            raise RuntimeError("The exported PDF still contains removable JPEG metadata segments.")
                except RuntimeError:
                    raise
                except Exception:
                    # The processing report separately lists formats or objects
                    # that could not be verified without changing their content.
                    pass
            for xref, keys in _history_objects(check):
                for key in keys & _HISTORY_KEYS:
                    if check.xref_get_key(xref, key)[0] != "null":
                        raise RuntimeError("The exported PDF still contains an editing-history record.")
        os.replace(str(staged), str(destination))


def clean_pdf(
    input_path: str,
    output_path: str,
    options: CleanOptions,
    status: Optional[Callable[[str], None]] = None,
    password: str = "",
) -> str:
    """Clean one PDF and return a processing report."""
    def say(message: str) -> None:
        if status:
            status(message)

    src = Path(input_path).expanduser().resolve()
    dst = Path(output_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Input PDF not found: {src}")
    if src == dst:
        raise ValueError("Output path must be different from the original PDF path.")
    if dst.suffix.lower() != ".pdf":
        raise ValueError("Output filename must end in .pdf.")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if options.top_percent < 0 or options.bottom_percent < 0:
        raise ValueError("Header/footer percentages cannot be negative.")
    if options.top_percent >= 100 or options.bottom_percent >= 100:
        raise ValueError("Header/footer percentage must be less than 100.")
    if options.top_percent + options.bottom_percent >= 100:
        raise ValueError("The top and bottom bands overlap or cover the entire page. Reduce the percentages.")

    doc = open_pdf(str(src), password)
    try:
        page_count = len(doc)
        redacted_phrase_matches = 0
        redacted_header_matches = 0
        redacted_footer_matches = 0
        redacted_area_pages = 0
        watermark_objects_removed = 0
        skipped_watermark_matches = 0
        skipped_header_matches = 0
        skipped_footer_matches = 0
        hidden_removed = 0
        hidden_skipped = 0
        hidden_ocr_kept = 0
        # Snapshot visible image placements before changing page streams. Automatic
        # detection only selects large, mostly transparent images; the manual XRef
        # field lets a user explicitly select image watermarks that use other methods.
        image_inventory, removed_image_xrefs, missing_image_xrefs, failed_image_xrefs = _remove_image_layers(doc, options)

        say(
            f"Opened {src.name} ({page_count} pages). "
            f"Image watermark layer(s) removed: {len(removed_image_xrefs)}. Preparing clean copy..."
        )

        for page_index in range(page_count):
            page = doc[page_index]
            counts = _clean_page_content(page, options)
            redacted_phrase_matches += counts["redacted_phrase_matches"]
            redacted_header_matches += counts["redacted_header_matches"]
            redacted_footer_matches += counts["redacted_footer_matches"]
            redacted_area_pages += counts["redacted_area_pages"]
            watermark_objects_removed += counts["watermark_objects_removed"]
            skipped_watermark_matches += counts["skipped_watermark_matches"]
            skipped_header_matches += counts["skipped_header_matches"]
            skipped_footer_matches += counts["skipped_footer_matches"]
            hidden_removed += counts["hidden_removed"]
            hidden_skipped += counts["hidden_skipped"]
            hidden_ocr_kept += counts["hidden_ocr_kept"]

            say(f"Processing page {page_index + 1} of {page_count}...")

        if options.remove_annotations:
            say("Removing page annotations and stamps...")
            for page in doc:
                try:
                    annots = list(page.annots() or [])
                except Exception:
                    annots = []
                for annot in annots:
                    try:
                        page.delete_annot(annot)
                    except Exception:
                        pass

        if options.remove_links:
            say("Removing page hyperlinks...")
            for page in doc:
                try:
                    links = list(page.get_links())
                except Exception:
                    links = []
                for link in links:
                    try:
                        page.delete_link(link)
                    except Exception:
                        pass

        # _save_history_free always scrubs metadata, attachments and scripts.
        say("Removing metadata from embedded image objects...")
        image_metadata_stats = _strip_image_metadata(doc)

        say("Saving optimized output copy...")
        _save_history_free(doc, dst)
        if not dst.is_file() or dst.stat().st_size == 0:
            raise RuntimeError("The output PDF was not created correctly.")

        report = [
            f"Cleaned copy saved: {dst}",
            f"Pages processed: {page_count}",
            f"Standalone watermark text objects removed directly: {watermark_objects_removed}",
            f"Watermark/custom text phrase matches removed by safe redaction: {redacted_phrase_matches}",
            f"Watermark/custom text matches skipped to protect overlapping content: {skipped_watermark_matches}",
            f"Automatic image-watermark detection: {'On' if options.remove_image_watermarks else 'Off'}",
            f"Image XRefs removed (replaced with transparent placeholders): {', '.join(map(str, removed_image_xrefs)) if removed_image_xrefs else 'None'}",
            f"Image XRefs requested but not found as visible image objects: {', '.join(map(str, missing_image_xrefs)) if missing_image_xrefs else 'None'}",
            f"Image XRefs that could not be removed: {', '.join(map(str, failed_image_xrefs)) if failed_image_xrefs else 'None'}",
            f"Header text matches redacted (top 25% only): {redacted_header_matches}",
            f"Header matches skipped to protect overlapping content: {skipped_header_matches}",
            f"Footer text matches redacted (bottom 25% only): {redacted_footer_matches}",
            f"Footer matches skipped to protect overlapping content: {skipped_footer_matches}",
            f"Pages with band/custom-area redactions: {redacted_area_pages}",
            f"Hidden/tracker text removed: {hidden_removed if options.remove_hidden_text else 'Off'}"
            + (f" (skipped {hidden_skipped} overlapping visible text; kept {hidden_ocr_kept} OCR-layer span(s))" if options.remove_hidden_text else ""),
            "Metadata removed: Yes (always cleared on export)",
            (
                f"Image metadata: inspected {image_metadata_stats['image_xrefs_scanned']} image object(s); "
                f"removed {image_metadata_stats['pdf_metadata_references_removed']} image-level PDF metadata reference(s); "
                f"stripped {image_metadata_stats['jpeg_metadata_segments_removed']} JPEG EXIF/XMP/IPTC/comment segment(s) "
                f"from {image_metadata_stats['jpeg_images_updated']} image(s)."
            ),
            "Inline/unresolved image instances without a standalone XRef (not rewritten): "
            + str(image_metadata_stats["inline_or_unresolved_image_instances"]),
            "Image streams not safely rewritten (for example JPEG 2000 or chained JPEG filters): "
            + (", ".join(map(str, image_metadata_stats["unsupported_image_xrefs"])) or "None"),
            "Image metadata cleanup errors: "
            + (", ".join(map(str, image_metadata_stats["failed_image_xrefs"])) or "None"),
            "Saved file history: earlier revisions, private editing data and cached thumbnails discarded",
            "Embedded files and document scripts: Removed (may contain older copies)",
            "Document identifiers: Regenerated",
            "Output encryption: Disabled (the saved PDF will not require a password)",
            f"Annotations removed: {'Yes' if options.remove_annotations else 'No'}",
            f"Hyperlinks removed: {'Yes' if options.remove_links else 'No'}",
            "Attachments/JavaScript cleanup: Yes (always cleared on export)",
            f"Output size: {dst.stat().st_size / 1024:.1f} KB",
        ]
        return "\n".join(report)
    finally:
        doc.close()


def unlock_pdf(input_path: str, output_path: str, password: str) -> str:
    """Save an unencrypted, history-cleaned copy without removing page content."""
    src = Path(input_path).expanduser().resolve()
    dst = Path(output_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Input PDF not found: {src}")
    if src == dst:
        raise ValueError("Output path must be different from the original PDF path.")
    if dst.suffix.lower() != ".pdf":
        raise ValueError("Output filename must end in .pdf.")
    dst.parent.mkdir(parents=True, exist_ok=True)

    with fitz.open(str(src)) as probe:
        source_required_password = bool(probe.needs_pass)
    doc = open_pdf(str(src), password)
    try:
        page_count = len(doc)
        image_metadata_stats = _strip_image_metadata(doc)
        _save_history_free(doc, dst)
    finally:
        doc.close()

    if not dst.is_file() or dst.stat().st_size == 0:
        raise RuntimeError("The unlocked PDF copy was not created correctly.")

    # Verify the result opens without any password.
    check = fitz.open(str(dst))
    try:
        if check.needs_pass:
            raise RuntimeError("The output still requires a password. Try another PDF viewer or method.")
        if len(check) != page_count:
            raise RuntimeError("The unlocked copy failed verification: its page count changed.")
    finally:
        check.close()

    return "\n".join([
        f"Unlocked copy saved: {dst}",
        f"Pages preserved: {page_count}",
        "Saved file history, document metadata, embedded files and scripts: Cleared",
        (
            f"Image metadata: inspected {image_metadata_stats['image_xrefs_scanned']} image object(s); "
            f"removed {image_metadata_stats['pdf_metadata_references_removed']} image-level PDF metadata reference(s); "
            f"stripped {image_metadata_stats['jpeg_metadata_segments_removed']} JPEG EXIF/XMP/IPTC/comment segment(s)."
        ),
        "Inline/unresolved image instances not rewritten: "
        + str(image_metadata_stats["inline_or_unresolved_image_instances"]),
        "Image XRefs with unsupported formats or cleanup errors: "
        + (", ".join(map(str, sorted(set(image_metadata_stats["unsupported_image_xrefs"] + image_metadata_stats["failed_image_xrefs"])))) or "None"),
        "Document identifiers: Regenerated",
        (
            "Password protection: Removed (output opens without a password)"
            if source_required_password
            else "Password protection: Source was not password-protected"
        ),
        f"Output size: {dst.stat().st_size / 1024:.1f} KB",
        "The original PDF was not changed.",
    ])



# ---------------------------------------------------------------------------
# Helpers added for the phone/tablet app (the functions above are the original
# desktop engine, including the shared export-history cleanup).
# ---------------------------------------------------------------------------
import json


_PREVIEW = {"key": None, "doc": None}


def close_preview_cache() -> None:
    """Release the document kept open for fast page flipping."""
    doc = _PREVIEW.get("doc")
    if doc is not None:
        try:
            doc.close()
        except Exception:
            pass
    _PREVIEW["key"] = None
    _PREVIEW["doc"] = None


def _preview_doc(path: str, password: str = ""):
    import os
    st = os.stat(path)
    key = (path, password, st.st_size, int(st.st_mtime))
    if _PREVIEW["key"] != key:
        close_preview_cache()
        _PREVIEW["doc"] = open_pdf(path, password)
        _PREVIEW["key"] = key
    return _PREVIEW["doc"]


def preview_pdf(path: str, password: str = "", page_index: int = 0, zoom: float = 1.2, clip: str = "") -> dict:
    """Render one page (or a clipped region, given as "x0,y0,x1,y1" page fractions) to JPEG bytes."""
    doc = _preview_doc(path, password)
    count = len(doc)
    page_index = max(0, min(int(page_index), count - 1))
    page = doc[page_index]
    w, h = page.rect.width, page.rect.height
    region = None
    if clip:
        try:
            fx0, fy0, fx1, fy1 = [float(v) for v in str(clip).split(",")]
            r = page.rect
            region = fitz.Rect(r.x0 + fx0 * r.width, r.y0 + fy0 * r.height, r.x0 + fx1 * r.width, r.y0 + fy1 * r.height) & r
            if region.is_empty:
                region = None
        except Exception:
            region = None
    span = max(region.width, region.height) if region else max(w, h)
    z = min(float(zoom), 2400.0 / max(span, 1.0))
    pix = page.get_pixmap(matrix=fitz.Matrix(z, z), clip=region, alpha=False)
    return {"png": pix.tobytes("jpeg", jpg_quality=85), "pages": count, "page": page_index, "w": w, "h": h}


def _reading_order(lines):
    """Header lines first, footer lines last, body top-to-bottom. Multi-column pages keep the
    document's own block order so a selection never runs across the other column."""
    def mid(l):
        return (l[1] + l[3]) / 2

    def hgt(l):
        return max(l[3] - l[1], 1e-6)

    head = [l for l in lines if mid(l) < 0.08]
    foot = [l for l in lines if mid(l) > 0.90]
    skip = {id(l) for l in head} | {id(l) for l in foot}
    body = [l for l in lines if id(l) not in skip]

    def rows(ls):
        out, row = [], []
        for l in sorted(ls, key=mid):
            if row and abs(mid(l) - mid(row[0])) > 0.5 * min(hgt(l), hgt(row[0])):
                out += sorted(row, key=lambda r: r[0])
                row = []
            row.append(l)
        return out + sorted(row, key=lambda r: r[0])

    multi = False
    ys = sorted(body, key=lambda l: l[1])
    for i, a in enumerate(ys):
        for b in ys[i + 1:]:
            if b[1] >= a[3] - 0.5 * min(hgt(a), hgt(b)):
                break
            if b[0] > a[2] + 0.02 or a[0] > b[2] + 0.02:
                multi = True
                break
        if multi:
            break
    return rows(head) + (body if multi else rows(body)) + rows(foot)


def page_text_lines(path: str, password: str = "", page_index: int = 0) -> str:
    """Text of one page as JSON for the copyable layer over the preview:
    {"lines": [[x0, y0, x1, y1, [[wx0, wy0, wx1, wy1, "word"], ...]], ...]} in 0..1 page fractions,
    in the orientation the page is rendered, in reading order."""
    doc = _preview_doc(path, password)
    page_index = max(0, min(int(page_index), len(doc) - 1))
    page = doc[page_index]
    rect, rot = page.rect, page.rotation_matrix
    w, h = max(rect.width, 1.0), max(rect.height, 1.0)
    groups, order = {}, []
    for x0, y0, x1, y1, word, block, line, _ in page.get_text("words"):
        if not str(word).strip():
            continue
        key = (block, line)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append((x0, y0, x1, y1, word))

    def nx(v):
        return round((v - rect.x0) / w, 4)

    def ny(v):
        return round((v - rect.y0) / h, 4)

    raw = []
    for key in order:
        words, ux0, uy0, ux1, uy1 = [], 9.0, 9.0, -9.0, -9.0
        for x0, y0, x1, y1, word in groups[key]:
            r = fitz.Rect(x0, y0, x1, y1) * rot
            wx0, wy0, wx1, wy1 = nx(r.x0), ny(r.y0), nx(r.x1), ny(r.y1)
            words.append([wx0, wy0, wx1, wy1, word])
            ux0, uy0, ux1, uy1 = min(ux0, wx0), min(uy0, wy0), max(ux1, wx1), max(uy1, wy1)
        raw.append([ux0, uy0, ux1, uy1, words])
    ordered = _reading_order(raw)
    lines, total = [], 0
    for line in ordered[:800]:
        total += len(line[4])
        if total > 3000 and line[1] < 0.90:
            continue
        lines.append(line)
    return json.dumps({"lines": lines})


def is_protected(path: str) -> bool:
    doc = fitz.open(path)
    try:
        return bool(doc.needs_pass)
    finally:
        doc.close()


def _emit(message: str) -> None:
    """Forward progress text to the web UI (no-op outside the browser)."""
    try:
        import js
        from pyodide.ffi import to_js
        js.postMessage(to_js({"type": "status", "text": message}, dict_converter=js.Object.fromEntries))
    except Exception:
        pass


def _options_from_job(o):
    return CleanOptions(
        remove_metadata=True,
        top_percent=float(o.get("top", 0)),
        bottom_percent=float(o.get("bottom", 0)),
        whole_margin_lines=o.get("whole_margin_lines") is True,
        whole_watermark_lines=o.get("whole_watermark_lines") is True,
        watermark_phrases=parse_phrases(o.get("watermark", "")),
        custom_text_phrases=parse_phrases(o.get("custom_text", "")),
        header_phrases=parse_phrases(o.get("header", "")),
        footer_phrases=parse_phrases(o.get("footer", "")),
        custom_regions=parse_regions(o.get("regions", "")),
        remove_image_watermarks=bool(o.get("remove_image_watermarks", True)),
        image_watermark_xrefs=parse_image_xrefs(o.get("xrefs", "")),
        remove_annotations=bool(o.get("remove_annotations", False)),
        remove_links=bool(o.get("remove_links", False)),
        remove_attachments_js=True,
        remove_hidden_text=bool(o.get("remove_hidden_text", False)),
    )


def run_job(job_json: str) -> str:
    """Entry point used by the web worker. Takes/returns JSON strings."""
    job = json.loads(job_json)
    kind = job["kind"]
    pw = job.get("password", "")
    if kind == "analyze":
        options = _options_from_job({
            "watermark": job.get("watermark", ""), "header": job.get("header", ""), "footer": job.get("footer", ""),
            **job.get("options", {}),
        })
        text = analyze_pdf(
            job["input"], options.watermark_phrases, pw, options.header_phrases, options.footer_phrases,
            status=_emit, whole_margin_lines=options.whole_margin_lines,
            whole_watermark_lines=options.whole_watermark_lines,
        )
        details = preview_cleanup(job["input"], options, pw, status=_emit)
        return json.dumps({"ok": True, "report": text, "details": details})
    if kind == "unlock":
        return json.dumps({"ok": True, "report": unlock_pdf(job["input"], job["output"], pw)})
    if kind == "clean":
        o = job["options"]
        opts = _options_from_job(o)
        return json.dumps({"ok": True, "report": clean_pdf(job["input"], job["output"], opts, status=_emit, password=pw)})
    raise ValueError("Unknown job: " + kind)
