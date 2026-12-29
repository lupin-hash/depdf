"""Run with: python tests/analysis-engine.test.py (requires native PyMuPDF)."""
import hashlib
import importlib.util
import json
import re
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('depdf_analysis_engine', Path(__file__).resolve().parents[1] / 'www/engine/pdf_engine.py')
engine = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = engine
spec.loader.exec_module(engine)
fitz = engine.fitz


class AnalysisPreviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.input = Path(self.temp.name) / 'source.pdf'
        self.output = Path(self.temp.name) / 'clean.pdf'

    def fixture(self, hidden=False, ocr=False):
        doc = fitz.open()
        page = doc.new_page(width=600, height=800)
        if ocr:
            page.insert_text((60, 400), 'Searchable scan text', render_mode=3)
        else:
            page.insert_text((60, 100), 'Header words')
            page.insert_text((60, 400), 'Body remains visible')
            page.insert_text((60, 750), 'Footer words')
            if hidden:
                page.insert_text((60, 300), 'Invisible tracker', render_mode=3)
        page.add_text_annot((400, 400), 'A reviewer comment')
        page.insert_link({'kind': fitz.LINK_URI, 'from': fitz.Rect(60, 390, 180, 410), 'uri': 'https://example.com/report'})
        doc.set_metadata({'author': '<img src=x onerror=globalThis.injected=1>', 'title': 'Example document'})
        doc.embfile_add('notes.txt', b'Attachment contents', filename='notes.txt')
        doc.save(self.input)
        doc.close()

    def options(self, **kwargs):
        return engine.CleanOptions(remove_metadata=False, remove_image_watermarks=False, **kwargs)

    def preview(self, options):
        before = hashlib.sha256(self.input.read_bytes()).digest()
        details = engine.preview_cleanup(str(self.input), options)
        self.assertEqual(hashlib.sha256(self.input.read_bytes()).digest(), before)
        self.assertFalse(self.output.exists())
        return details

    def assert_cleaned(self, options, removed, kept):
        engine.clean_pdf(str(self.input), str(self.output), options)
        with fitz.open(self.output) as doc:
            text = '\n'.join(p.get_text() for p in doc)
        for value in removed:
            self.assertNotIn(value, text)
        for value in kept:
            self.assertIn(value, text)

    def test_imperfect_whole_lines_preview_and_batch_job(self):
        doc = fitz.open()
        for n in [1, 12]:
            page = doc.new_page(width=600, height=800)
            for y, text in [(50, f'Q4 Annual Summary | Page {n}'),
                            (300, 'Annual Summary in body'),
                            (360, 'Internal Confidential Copy 34'),
                            (390, 'Keep confidentially distinct'),
                            (760, f'Prepared by Sample Company {n}')]:
                page.insert_text((55, y), text)
            page.insert_text((410, 360), 'Keep column')
        doc.save(self.input)
        doc.close()
        opts = dict(header='Anual summary', footer='Sample Compny 9',
                    watermark='Confidentail Copy', whole_margin_lines=True,
                    whole_watermark_lines=True, remove_image_watermarks=False)
        job = dict(input=str(self.input), options=opts)
        info = json.loads(engine.run_job(json.dumps(dict(job, kind='analyze'))))
        affected = ' '.join(i['text'] for i in info['details']['text']['items'])
        for phrase in ['Q4', 'Internal', 'Prepared', '34']:
            self.assertIn(phrase, affected)
        self.assertNotIn('Keep', affected)
        self.assertEqual(info['report'].count('2 text match(es)'), 3)
        engine.run_job(json.dumps(dict(job, kind='clean', output=str(self.output))))
        with fitz.open(self.output) as cleaned:
            self.assertEqual(len(cleaned), 2)
            for page in cleaned:
                self.assertEqual(page.get_text().splitlines(), [
                    'Annual Summary in body', 'Keep confidentially distinct', 'Keep column'])
                self.assertTrue(page.get_pixmap().width)

    def test_line_guards_and_default_phrase_mode(self):
        doc = fitz.open()
        page = doc.new_page()
        for n, text in enumerate(['Keep Report suffix', 'Annual', 'Summary', 'Important 1234', 'Reporter notes']):
            page.insert_text((60, 50 + n * 35), text)
        doc.save(self.input)
        doc.close()
        self.assert_cleaned(self.options(header_phrases=['Report']), ['Keep Report suffix'], ['Keep', 'suffix'])
        self.assert_cleaned(self.options(whole_watermark_lines=True,
            watermark_phrases=['Annual Summary', '1234', 'port']),
            [], ['Keep Report suffix', 'Annual', 'Summary', 'Important 1234', 'Reporter notes'])

    def test_rotated_margins_follow_displayed_page(self):
        with fitz.open() as doc:
            page = doc.new_page(width=600, height=800)
            page.insert_text((60, 420), 'Annual Summary', rotate=90)
            page.insert_text((300, 140), 'Annual Summary body', rotate=90)
            page.insert_text((550, 420), 'Footer company', rotate=90)
            page.set_rotation(90)
            doc.save(self.input)
        for whole in (False, True):
            options = self.options(header_phrases=['Annual Summary'],
                                   footer_phrases=['Footer compny'], whole_margin_lines=whole)
            self.assertEqual(self.preview(options)['text']['total'], 4)
            self.assert_cleaned(options, ['Footer company'], ['Annual Summary body'])
            self.output.unlink()

    def test_header_preview_matches_real_cleanup_without_changing_original(self):
        self.fixture()
        options = self.options(top_percent=25)
        details = self.preview(options)
        self.assertEqual(details['text']['total'], 2)
        self.assertEqual(details['text']['items'][0]['page'], 1)
        self.assertEqual(details['text']['items'][0]['text'], 'Header words')
        self.assert_cleaned(options, ['Header words'], ['Body remains visible', 'Footer words'])

    def test_off_settings_keep_text_but_still_explain_detected_items(self):
        self.fixture()
        details = self.preview(self.options())
        self.assertFalse(details['text']['enabled'])
        self.assertEqual(details['text']['items'], [])
        self.assertFalse(details['links']['enabled'])
        self.assertIn('https://example.com/report', details['links']['items'][0]['text'])
        self.assertIn('A reviewer comment', details['annotations']['items'][0]['text'])
        self.assertEqual(details['attachments']['items'][0]['text'], 'notes.txt')
        self.assertTrue(any('<img' in item['text'] for item in details['metadata']['items']))

    def test_footer_and_custom_area_are_included(self):
        self.fixture()
        options = self.options(bottom_percent=10, custom_regions=[(0, 45, 50, 55)])
        details = self.preview(options)
        text = details['text']['items'][0]['text']
        self.assertIn('Footer words', text)
        self.assertIn('Body remains visible', text)
        self.assertNotIn('Header words', text)
        self.assert_cleaned(options, ['Footer words', 'Body remains visible'], ['Header words'])

    def test_watermark_phrase_preview_uses_cleanup_rules(self):
        self.fixture()
        options = self.options(watermark_phrases=['Header words'])
        details = self.preview(options)
        self.assertIn('Header words', details['text']['items'][0]['text'])
        self.assert_cleaned(options, ['Header words'], ['Body remains visible'])

    def test_custom_phrase_removal_preserves_rotated_text_background(self):
        doc = fitz.open()
        page = doc.new_page(width=320, height=500)
        page.draw_rect(page.rect, color=(0.05, 0.05, 0.05), fill=(0.05, 0.05, 0.05))
        for offset in range(-500, 600, 35):
            page.draw_line((offset, 0), (offset + 500, 500), color=(0.14, 0.14, 0.14), width=0.7)
            page.draw_line((offset, 500), (offset + 500, 0), color=(0.14, 0.14, 0.14), width=0.7)
        background = page.get_pixmap(alpha=False)
        page.insert_text((305, 150), 'REMOVE THIS', fontsize=20, color=(1, 1, 1), rotate=90)
        target = page.search_for('REMOVE THIS')[0]
        doc.save(self.input)
        doc.close()

        options = self.options(custom_text_phrases=['REMOVE THIS'])
        engine.clean_pdf(str(self.input), str(self.output), options)
        with fitz.open(self.output) as cleaned:
            self.assertNotIn('REMOVE THIS', cleaned[0].get_text())
            result = cleaned[0].get_pixmap(alpha=False)

        x0 = max(0, int(target.x0))
        y0 = max(0, int(target.y0))
        x1 = min(background.width, int(target.x1) + 1)
        y1 = min(background.height, int(target.y1) + 1)

        def crop(pix):
            return b''.join(
                pix.samples[row * pix.stride + x0 * pix.n:row * pix.stride + x1 * pix.n]
                for row in range(y0, y1)
            )

        self.assertEqual(crop(background), crop(result))

    def test_hidden_text_is_shown_and_actual_removals_match(self):
        self.fixture(hidden=True)
        options = self.options(remove_hidden_text=True)
        details = self.preview(options)
        self.assertTrue(any('Invisible tracker' in i['text'] for i in details['hidden']['items']))
        self.assertIn('Invisible tracker', '\n'.join(i['text'] for i in details['text']['items']))
        self.assert_cleaned(options, ['Invisible tracker'], ['Body remains visible'])

    def test_searchable_ocr_layer_is_protected(self):
        self.fixture(ocr=True)
        options = self.options(remove_hidden_text=True)
        details = self.preview(options)
        self.assertGreater(details['hidden']['ocr_kept'], 0)
        self.assertEqual(details['text']['total'], 0)
        self.assert_cleaned(options, [], ['Searchable scan text'])

    def test_job_protocol_returns_details_and_honors_options(self):
        self.fixture()
        result = json.loads(engine.run_job(json.dumps({'kind': 'analyze', 'input': str(self.input), 'options': {'top': 25, 'remove_links': True, 'remove_annotations': True, 'remove_extras': True}})))
        self.assertIn('Pages: 1', result['report'])
        self.assertEqual(result['details']['text']['total'], 2)
        self.assertTrue(result['details']['links']['enabled'])
        self.assertTrue(result['details']['annotations']['enabled'])
        self.assertTrue(result['details']['attachments']['enabled'])

    def history_fixture(self):
        doc = fitz.open()
        page = doc.new_page(width=600, height=800)
        page.insert_text((60, 100), 'Previous page version')
        doc.set_metadata({'author': 'OLD_REVISION_AUTHOR_MARKER', 'title': 'Old saved title'})
        doc.save(self.input)
        doc.close()
        old_copy = self.input.read_bytes()
        doc = fitz.open(self.input)
        page = doc[0]
        for xref in page.get_contents():
            doc.update_stream(xref, b'')
        page.insert_text((60, 100), 'Current version only')
        doc.set_metadata({'author': 'CURRENT_HISTORY_AUTHOR_MARKER', 'creationDate': 'D:20200101000000', 'modDate': 'D:20260101000000'})
        doc.set_xml_metadata('<x:xmpmeta xmlns:x="adobe:ns:meta/"><history>OLD_XMP_HISTORY_MARKER</history></x:xmpmeta>')
        private = doc.get_new_xref()
        doc.update_object(private, '<< /Source (PRIVATE_EDITOR_HISTORY_MARKER) >>')
        record = f'<< /Editor << /Private {private} 0 R /LastModified (D:20260101000000) >> >>'
        doc.xref_set_key(doc.pdf_catalog(), 'PieceInfo', record)
        doc.xref_set_key(page.xref, 'PieceInfo', record)
        doc.xref_set_key(page.xref, 'LastModified', '(D:20260101000000)')
        unused = doc.get_new_xref()
        doc.update_object(unused, '<< /Secret (UNREACHABLE_HISTORY_MARKER) >>')
        thumb = doc.get_new_xref()
        doc.update_object(thumb, '<< /Type /XObject /Subtype /Image /Width 1 /Height 1 /ColorSpace /DeviceRGB /BitsPerComponent 8 /Secret (THUMBNAIL_HISTORY_MARKER) >>')
        doc.update_stream(thumb, bytes([0, 0, 0]))
        doc.xref_set_key(page.xref, 'Thumb', f'{thumb} 0 R')
        doc.embfile_add('previous-version.pdf', old_copy, filename='previous-version.pdf')
        page.add_file_annot((400, 500), old_copy, filename='source-backup.pdf')
        note = page.add_text_annot((420, 400), 'Current comment stays')
        note.set_info(title='OLD_ANNOTATION_AUTHOR_MARKER', creationDate='D:20200101000000', modDate='D:20260101000000')
        doc.saveIncr()
        doc.close()

    def assert_no_saved_history(self, password=''):
        original = self.input.read_bytes()
        with engine.open_pdf(str(self.input), password) as source:
            source_ids = source.xref_get_key(-1, 'ID')[1]
        with fitz.open(self.output) as doc:
            self.assertFalse(doc.needs_pass)
            self.assertEqual(doc.xref_get_key(-1, 'Prev')[0], 'null')
            self.assertEqual(doc.xref_get_key(-1, 'Info')[0], 'null')
            self.assertEqual(doc.get_xml_metadata(), '')
            self.assertEqual(doc.embfile_count(), 0)
            new_ids = doc.xref_get_key(-1, 'ID')[1]
            self.assertFalse(set(re.findall(r'<([0-9A-Fa-f]+)>', source_ids)) & set(re.findall(r'<([0-9A-Fa-f]+)>', new_ids)))
            self.assertIn('Current version only', doc[0].get_text())
            self.assertTrue(any(a.info.get('content') == 'Current comment stays' for a in (doc[0].annots() or [])))
            recovered = []
            for xref in range(1, doc.xref_length()):
                recovered.append(doc.xref_object(xref).encode())
                if doc.xref_is_stream(xref):
                    recovered.append(doc.xref_stream(xref))
            recovered = b'\n'.join(recovered)
            for marker in [b'OLD_REVISION_AUTHOR_MARKER', b'CURRENT_HISTORY_AUTHOR_MARKER', b'OLD_XMP_HISTORY_MARKER', b'PRIVATE_EDITOR_HISTORY_MARKER', b'UNREACHABLE_HISTORY_MARKER', b'THUMBNAIL_HISTORY_MARKER', b'OLD_ANNOTATION_AUTHOR_MARKER']:
                self.assertNotIn(marker, recovered)
        self.assertEqual(self.input.read_bytes(), original)
        self.assertEqual(self.output.read_bytes().count(b'startxref'), 1)

    def test_clean_export_discards_revisions_private_records_and_embedded_copies(self):
        self.history_fixture()
        self.assertGreater(self.input.read_bytes().count(b'startxref'), 1)
        before = self.input.read_bytes()
        details = self.preview(self.options())
        self.assertTrue(details['history']['enabled'])
        self.assertIn('Earlier saved revisions found', details['history']['items'][0]['text'])
        self.assertTrue(details['metadata']['enabled'])
        self.assertTrue(details['attachments']['enabled'])
        engine.clean_pdf(str(self.input), str(self.output), self.options())
        self.assertEqual(self.input.read_bytes(), before)
        self.assert_no_saved_history()

    def test_unlock_also_discards_saved_history(self):
        self.history_fixture()
        engine.unlock_pdf(str(self.input), str(self.output), password="")
        self.assert_no_saved_history()

    def test_encrypted_unlock_strips_history_and_keeps_current_page(self):
        self.history_fixture()
        source_file = self.input
        for mode in [fitz.PDF_ENCRYPT_AES_128, fitz.PDF_ENCRYPT_AES_256]:
            with self.subTest(encryption=mode):
                encrypted = Path(self.temp.name) / f'encrypted-{mode}.pdf'
                with fitz.open(source_file) as doc:
                    doc.save(encrypted, encryption=mode, owner_pw='fixture-owner', user_pw='fixture-reader', garbage=4, clean=True, deflate=True)
                self.input = encrypted
                with engine.open_pdf(str(self.input), 'fixture-reader') as source:
                    self.assertIn('Current version only', source[0].get_text())
                engine.unlock_pdf(str(self.input), str(self.output), password='fixture-reader')
                self.assert_no_saved_history(password='fixture-reader')

    def test_large_documents_use_the_same_history_policy(self):
        self.history_fixture()
        large = Path(self.temp.name) / 'large.pdf'
        with fitz.open(self.input) as doc:
            for _ in range(99):
                doc.new_page()
            tags = []
            for i in range(4100):
                tag = doc.get_new_xref()
                tags.append(f"{tag} 0 R")
                extra = " /PieceInfo (PRIVATE_EDITOR_HISTORY_MARKER)" if i == 4099 else ""
                doc.update_object(tag, f"<< /Type /StructElem /S /Span{extra} >>")
            doc.xref_set_key(doc.pdf_catalog(), "TestTags", "[" + " ".join(tags) + "]")
            doc.save(large)
        self.input = large
        engine.clean_pdf(str(self.input), str(self.output), self.options())
        with fitz.open(self.output) as doc:
            self.assertEqual(len(doc), 100)
            self.assertGreater(doc.xref_length(), 4096)
        self.assert_no_saved_history()

    def test_live_form_names_and_values_survive_history_cleanup(self):
        self.history_fixture()
        doc = fitz.open(self.input)
        page = doc[0]
        widget = fitz.Widget()
        widget.field_type = fitz.PDF_WIDGET_TYPE_TEXT
        widget.field_name = 'customer_name'
        widget.field_value = 'Current form value'
        widget.rect = fitz.Rect(60, 500, 240, 530)
        page.add_widget(widget)
        doc.saveIncr()
        doc.close()
        engine.clean_pdf(str(self.input), str(self.output), self.options())
        with fitz.open(self.output) as result:
            widgets = list(result[0].widgets())
            self.assertEqual(len(widgets), 1)
            self.assertEqual(widgets[0].field_name, 'customer_name')
            self.assertEqual(widgets[0].field_value, 'Current form value')

    def test_failed_export_does_not_replace_a_previous_verified_copy(self):
        self.fixture()
        with fitz.open() as previous:
            previous.new_page().insert_text((60, 100), 'Previous valid export')
            previous.save(self.output)
        original_output = self.output.read_bytes()
        original_input = self.input.read_bytes()
        def fail_save(doc, destination, **kwargs):
            Path(destination).write_bytes(b'Unverified partial export')
            raise RuntimeError('Simulated interrupted export')
        with patch.object(fitz.Document, 'save', fail_save):
            with self.assertRaisesRegex(RuntimeError, 'interrupted'):
                engine.clean_pdf(str(self.input), str(self.output), self.options())
        self.assertEqual(self.output.read_bytes(), original_output)
        self.assertEqual(self.input.read_bytes(), original_input)
        self.assertFalse(list(Path(self.temp.name).glob('depdf-history-*')))

    def test_repeated_images_resolve_without_pixel_hashes(self):
        with fitz.open() as doc:
            page = doc.new_page()
            first = page.insert_image((10, 10, 90, 90), stream=b"P6\n1 1\n255\nabc")
            page.insert_text((20, 120), "Between images")
            page.insert_image((10, 150, 90, 230), xref=first)
            second = page.insert_image((10, 250, 90, 330), stream=b"P6\n1 1\n255\ndef")
            expected = page.get_image_info(xrefs=True)
            with patch.object(fitz.Page, "get_image_info", side_effect=AssertionError("pixel hash")):
                actual = engine._page_image_info(page)
            self.assertEqual([i["xref"] for i in actual], [first, first, second])
            self.assertEqual([i["bbox"] for i in actual], [i["bbox"] for i in expected])

    def test_overlapping_double_watermark_and_opaque_placeholder(self):
        with fitz.open() as doc:
            for i in range(3):
                page = doc.new_page(width=300, height=300)
                page.insert_text((50, 150), "Keep body text")
                for mode in (0, 1):
                    page.insert_text((50, 150), "Sample Mark  132", render_mode=mode)
                if i < 2:
                    mask = doc.get_new_xref()
                    image = doc.get_new_xref()
                    attrs = "/Type /XObject /Subtype /Image /Width 1 /Height 1 /BitsPerComponent 1 /ColorSpace /DeviceGray"
                    doc.update_object(mask, f"<<{attrs}>>")
                    doc.update_stream(mask, bytes([255 if i else 0]))
                    doc.update_object(image, f"<<{attrs} /SMask {mask} 0 R>>")
                    doc.update_stream(image, b"\\x00")
                page.insert_image(page.rect, xref=image)
            doc.save(self.input)
        opts = engine.CleanOptions(watermark_phrases=["Sample Mark"], whole_watermark_lines=True)
        # Two independently painted copies of three words on each page.
        self.assertEqual(self.preview(opts)["text"]["total"], 18)
        self.assert_cleaned(opts, ["Sample Mark"], ["Keep body text"])
        with fitz.open(self.output) as doc:
            for page in doc:
                self.assertEqual(page.get_pixmap().pixel(100, 100), (255, 255, 255))
                self.assertEqual(page.get_text().strip(), "Keep body text")

    def test_watermark_preserves_inherited_font_color_and_following_text(self):
        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_font(fontname="helv")
            xref = doc.get_new_xref()
            doc.update_object(xref, "<<>>")
            doc.update_stream(xref, b"BT /helv 14 Tf 1 0 0 rg 30 700 Td "
                              b"[(DR) 20 <41> (F\\124)] TJ ET BT 30 640 Td (KEEP) Tj ET")
            page.set_contents(xref)
            doc.save(self.input)
        opts = self.options(watermark_phrases=["DRAFT"])
        self.assertEqual(self.preview(opts)["text"]["total"], 1)
        self.assert_cleaned(opts, ["DRAFT"], ["KEEP"])
        with fitz.open(self.output) as doc:
            span = doc[0].get_text("dict")["blocks"][0]["lines"][0]["spans"][0]
            self.assertEqual((span["size"], span["color"]), (14, 0xff0000))

    def test_inline_pixels_are_not_text_even_after_false_end_marker(self):
        data = b"BI /W 20 /H 1 /BPC 8 /CS /G ID EI  BT (DRAFT) Tj ET EI"
        self.assertEqual(list(engine._shown_text_objects(data)), [])

    def test_invalid_utf8_does_not_truncate_a_word_to_a_watermark(self):
        self.assertFalse(engine._text_strings_match_phrase([b"DRAFT\xe9"], {"draft"}))
        self.assertTrue(engine._text_strings_match_phrase([b"DRAFT\xe9"], {"drafté"}))

    def test_multiple_watermarks_and_split_text(self):
        stream = b"% BT ignored ET\nBT [(DR) 20 (AFT)] TJ ET BT (Body ET) Tj ET BT (COPY) Tj ET"
        objects = list(engine._shown_text_objects(stream))
        self.assertEqual([o[2] for o in objects], [[b"DR", b"AFT"], [b"Body ET"], [b"COPY"]])
        targets = {"draft", "copy"}
        self.assertEqual([engine._text_strings_match_phrase(o[2], targets) for o in objects],
                         [True, False, True])

    def test_text_scanner_respects_strings_names_comments_and_hex(self):
        data = (b"/BT /ET % BT (not text) Tj ET\r"
                b"BT /ET 10 Tf (keep (nested) \\(ET\\)) Tj ET "
                b"BT [<44 52> -10 (AF) <54>] TJ ET")
        objects = list(engine._shown_text_objects(data))
        self.assertEqual([obj[2] for obj in objects],
                         [[b"keep (nested) (ET)"], [b"DR", b"AF", b"T"]])
        self.assertEqual(data[objects[1][0]:objects[1][1]], b"BT [<44 52> -10 (AF) <54>] TJ ET")

    def test_invalid_bands_are_rejected(self):
        self.fixture()
        with self.assertRaises(ValueError):
            self.preview(self.options(top_percent=70, bottom_percent=40))


if __name__ == '__main__':
    unittest.main(verbosity=2)
