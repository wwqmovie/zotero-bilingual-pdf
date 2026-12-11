"""Run using the installed engine's runtime/python.exe. All requests stay on localhost."""

import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from http.server import ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_api import Handler
from worker import assemble, normalize_text_fonts, pymupdf
from paper_tables import restore_numeric_positions


class LayoutTests(unittest.TestCase):
    def test_legacy_pair_rebuild_preserves_original_left_and_numeric_positions(self):
        with TemporaryDirectory() as tmp:
            directory = Path(tmp)
            original, pair, final, mono = (directory / p for p in ("en.pdf", "old.pdf", "result.pdf", "chinese.pdf"))
            area = pymupdf.Rect(25, 48, 240, 115)
            with pymupdf.open() as doc:
                page = doc.new_page(width=270, height=200)
                page.insert_text((30, 62), "Average DSC")
                page.insert_text((85, 90), "76.83", fontname="hebo", fontsize=8)
                doc.save(original)
            with pymupdf.open(original) as source, pymupdf.open() as doc:
                page = doc.new_page(width=540, height=200)
                page.insert_text((28, 62), "Old left-side content")
                page.insert_text((300, 62), "平均值", fontname="china-s", fontsize=9)
                page.insert_text((358.3, 90), "76.83", fontname="hebo", fontsize=8)
                restore_numeric_positions(source[0], page, [area], offset=270)
                doc.save(pair)
            targets = {"bilingual": final, "chinese": mono}
            self.assertEqual(assemble(original, original, pair, targets, paired_input=True), (1, []))
            with pymupdf.open(original) as source, pymupdf.open(final) as actual, pymupdf.open(mono) as chinese:
                en, both = source[0], actual[0]
                self.assertEqual(en.get_pixmap().samples, both.get_pixmap(clip=en.rect).samples)
                xs = [r.x0-270 for r in both.search_for("76.83") if r.x0 >= 270]
                self.assertEqual(len(xs), 1)
                self.assertAlmostEqual(xs[0], en.search_for("76.83")[0].x0, places=2)
                self.assertEqual(chinese[0].rect, en.rect)
                self.assertNotIn("Old left-side content", chinese[0].get_text())
                self.assertAlmostEqual(chinese[0].search_for("76.83")[0].x0, xs[0], places=2)

    def test_unfamiliar_body_font_recognized_without_changing_equation_or_code_faces(self):
        with pymupdf.open() as sample:
            page = sample.new_page()
            examples = [
                ("Book", "helv", "ObservatoryMathSerif", (
                    "The blue marker was visible in the northern part of the sky.",
                    "The team completed the second observation after the rain.")),
                ("Eq", "tiro", "NewCMMath-Book", ("x + y = 12", "a = b + c")),
                ("CodeSample", "cour", "LaboratoryCode", (
                    "// calculate the value of the change in the current frame",
                    "if (value == 5) { return the_value_for_this_frame; }")),
            ]
            y = 60
            for resource, face, name, lines in examples:
                xref = page.insert_font(fontname=resource, fontbuffer=pymupdf.Font(face).buffer)
                for line in lines:
                    page.insert_text((45, y), line, fontname=resource, fontsize=10)
                    y += 18
                child = int(re.search(r"(\d+)\s+\d+\s+R", sample.xref_get_key(xref, "DescendantFonts")[1])[1])
                descriptor = int(sample.xref_get_key(child, "FontDescriptor")[1].split()[0])
                for font_xref, key in ((xref, "BaseFont"), (child, "BaseFont"), (descriptor, "FontName")):
                    sample.xref_set_key(font_xref, key, "/" + name)
            raw = sample.tobytes()
        with pymupdf.open("pdf", raw) as doc:
            self.assertTrue(normalize_text_fonts(doc))
            names = {font[3] for font in doc[0].get_fonts()}
            self.assertEqual(names, {"PaperTextFace0-Regular", "NewCMMath-Book", "LaboratoryCode"})

    def test_newcm_text_can_be_translated_while_math_remains_protected(self):
        with pymupdf.open() as document:
            page = document.new_page()
            for resource, name, face in (("TextFace", "ABCDEF+NewCMSans10-BookOblique", "helv"),
                                         ("MathFace", "NewCMMath-Book", "tiro")):
                font = page.insert_font(fontname=resource, fontbuffer=pymupdf.Font(face).buffer)
                document.xref_set_key(font, "BaseFont", "/" + name)
            self.assertTrue(normalize_text_fonts(document))
            self.assertEqual({font[3] for font in page.get_fonts()}, {"ABCDEF+PaperTextSans10-BookOblique", "NewCMMath-Book"})

    def test_rotated_annotated_original(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source, translated, result = (folder / name for name in ("en.pdf", "zh.pdf", "pair.pdf"))
            with pymupdf.open() as document:
                page = document.new_page(width=360, height=510)
                page.insert_text((40, 65), "Reading sample")
                page.add_highlight_annot(page.search_for("Reading"))
                page.set_rotation(90)
                document.save(source)
            with pymupdf.open() as document:
                page = document.new_page(width=510, height=360)
                page.insert_text((40, 65), "中文样稿", fontname="china-s")
                document.save(translated)
            self.assertEqual(assemble(source, source, translated, {"bilingual": result}), (1, []))
            with pymupdf.open(source) as original, pymupdf.open(result) as pair:
                left = original[0]
                plain = left.get_pixmap()
                embedded = pair[0].get_pixmap(clip=left.rect)
                self.assertEqual((plain.width, plain.height), (embedded.width, embedded.height))
                # Baking a translucent highlight can round a colour channel by 1–2 levels.
                self.assertLessEqual(max(abs(v - w) for v, w in zip(plain.samples, embedded.samples)), 2)

    def test_scanned_page_has_no_original_ink_behind_chinese(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / "sample.pdf"
            with pymupdf.open() as document, pymupdf.open() as raster:
                first = document.new_page(width=595, height=842)
                first.insert_text((55, 100), "A reading layout test", fontsize=18)
                first.insert_text((55, 145), "A student placed a glass of water near a window.", fontsize=13)
                scan = raster.new_page(width=595, height=842)
                scan.insert_text((55, 114), "This second page contains English text to check the page order.", fontsize=15)
                scan.draw_rect((60, 185, 155, 240), color=(0.05, 0.2, 0.9), width=2)
                second = document.new_page(width=595, height=842)
                second.insert_image(second.rect, pixmap=scan.get_pixmap(dpi=160))
                document.set_toc([[1, "Sample", 1], [1, "Scan", 2]])
                document.save(source)
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            with server:
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                try:
                    job = dict(action="translate", baseURL=f"http://127.0.0.1:{server.server_port}/v1",
                               key="local-test-only", model="layout-fixture-regression", input=str(source),
                               work=str(folder), outputs=["bilingual", "chinese"])
                    proc = subprocess.run([sys.executable, str(ROOT / "worker.py")], input=json.dumps(job),
                                          text=True, capture_output=True, timeout=180)
                    self.assertEqual(proc.returncode, 0, proc.stdout[-900:])
                finally:
                    server.shutdown()
                    thread.join()
            cached = folder / "cached"
            cached.mkdir()
            job = dict(action="translate", input=str(source), work=str(cached), outputs=["chinese"],
                       cached={"format": "bilingual", "path": str(folder / "bilingual.pdf")})
            proc = subprocess.run([sys.executable, str(ROOT / "worker.py")], input=json.dumps(job),
                                  text=True, capture_output=True, timeout=45)
            self.assertEqual(proc.returncode, 0, proc.stdout[-900:])
            rebuilt = folder / "rebuilt"
            rebuilt.mkdir()
            job.update(work=str(rebuilt), outputs=["bilingual"],
                       cached={"format": "chinese", "path": str(cached / "chinese.pdf")})
            proc = subprocess.run([sys.executable, str(ROOT / "worker.py")], input=json.dumps(job),
                                  text=True, capture_output=True, timeout=45)
            self.assertEqual(proc.returncode, 0, proc.stdout[-900:])
            with (pymupdf.open(source) as original, pymupdf.open(folder / "bilingual.pdf") as pair,
                  pymupdf.open(folder / "chinese.pdf") as mono, pymupdf.open(cached / "chinese.pdf") as from_pair,
                  pymupdf.open(rebuilt / "bilingual.pdf") as from_mono):
                self.assertEqual(len(pair), len(original))
                for document in (pair, mono, from_pair, from_mono):
                    self.assertEqual(document.get_toc(), original.get_toc())
                    self.assertEqual(len(document), len(original))
                for en, both, zh, reused_zh, reused_both in zip(original, pair, mono, from_pair, from_mono):
                    w, h = en.rect.width, en.rect.height
                    self.assertEqual(both.rect, pymupdf.Rect(0, 0, w * 2, h))
                    self.assertEqual(en.get_pixmap().samples, both.get_pixmap(clip=en.rect).samples)
                    right = pymupdf.Rect(w, 0, w * 2, h)
                    self.assertEqual(both.get_pixmap().samples, reused_both.get_pixmap().samples)
                    for page in (zh, reused_zh):
                        self.assertEqual(page.rect, en.rect)
                        self.assertRegex(page.get_text(), r"[\u3400-\u9fff]")
                        self.assertNotIn("A reading layout test", page.get_text())
                        self.assertEqual(both.get_pixmap(clip=right).samples, page.get_pixmap().samples)
                self.assertEqual(len(from_pair[1].get_images()), len(mono[1].get_images()))
                # Long English line reaches this patch. The shorter Chinese line ends before it.
                end = pymupdf.Rect(390, 100, 451, 116)
                self.assertGreater(sum(b < 180 for b in original[1].get_pixmap(clip=end).samples), 160)
                self.assertLess(sum(b < 180 for b in pair[1].get_pixmap(clip=end + (w, 0, w, 0)).samples), 25)
                figure = pymupdf.Rect(w + 56, 180, w + 160, 245)
                self.assertGreater(sum(b < 100 for b in pair[1].get_pixmap(clip=figure).samples), 300)


if __name__ == "__main__":
    unittest.main()
