"""Run using the installed engine's runtime/python.exe. All requests stay on localhost."""

import json
from contextlib import redirect_stdout
from io import StringIO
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
from worker import (JobError, PaperTranslator, assemble, clean_inline_markers, clean_llm_reply,
                    missing_approximate_percentages, normalize_text_fonts, pymupdf, reuse_outputs)
from paper_references import reference_repairs
from paper_tables import restore_numeric_positions


class LayoutTests(unittest.TestCase):
    def test_reflows_overlapping_references_from_the_saved_pair_without_an_api(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, saved = root / "en.pdf", root / "old.pdf"
            outputs = {"bilingual": root / "pair.pdf", "chinese": root / "zh.pdf"}
            with pymupdf.open() as document:
                page = document.new_page(width=298, height=250)
                page.insert_text((24, 58), "References", fontname="tibo", fontsize=12)
                page.insert_text((24, 86), "[1] Chen and He. Exploring simple Siamese", fontsize=8)
                page.insert_text((40, 96), "representation learning. In CVPR, 2021.", fontsize=8)
                page.insert_text((24, 114), "[2] Wang et al. A source with ID arXiv:2106.13112, 2021.", fontsize=8)
                page.insert_text((24, 142), "[3] Zhou et al. Images and scenes. In ICCV, 2017.", fontsize=8)
                page.insert_text((24, 208), "A footer outside the bibliography.", fontsize=8)
                document.save(source)
            with pymupdf.open(source) as original, pymupdf.open() as document:
                page = document.new_page(width=596, height=250)
                page.show_pdf_page(original[0].rect, original, 0)
                page.insert_text((322, 58), "参考文献", fontname="china-s", fontsize=12)
                page.insert_text((322, 86), "[1] Chen and He.", fontsize=8)
                page.insert_text((349, 86), "探索孪生表示学习。", fontname="china-s", fontsize=8)
                page.insert_text((338, 96), "In CVPR, 2021.", fontsize=8)
                page.insert_text((322, 114), "[2] Wang et al. arXiv:210613112, 2021.", fontsize=8)
                page.insert_text((322, 142), "[3] Zhou et al. In ICCV, 2016.", fontsize=8)
                page.insert_text((322, 208), "原有页脚", fontname="china-s", fontsize=8)
                document.save(saved)
            with pymupdf.open(source) as original, pymupdf.open(saved) as pair:
                self.assertEqual(len(list(reference_repairs(original, pair, paired=True))), 1)
            activity = StringIO()
            with redirect_stdout(activity):
                self.assertTrue(reuse_outputs(source, {"bilingual": str(saved)}, outputs))
            self.assertEqual(json.loads(activity.getvalue().splitlines()[-1])["reusedFormats"], [])
            with (pymupdf.open(source) as original, pymupdf.open(outputs["bilingual"]) as pair,
                  pymupdf.open(outputs["chinese"]) as chinese):
                self.assertFalse(list(reference_repairs(original, pair, paired=True)))
                self.assertEqual(pair[0].get_pixmap(clip=original[0].rect).samples, original[0].get_pixmap().samples)
                self.assertEqual(pair[0].get_pixmap(clip=(298, 0, 596, 250)).samples, chinese[0].get_pixmap().samples)
                text = chinese[0].get_text()
                self.assertEqual(sorted(re.findall(r"\[\d\]", text)), ["[1]", "[2]", "[3]"])
                self.assertIn("探索孪生表示学习", text)
                self.assertIn("In CVPR, 2021.", text)
                self.assertIn("arXiv:2106.13112", text)
                self.assertNotIn("210613112", text)
                self.assertIn("Images and scenes. In ICCV, 2017.", text)
                self.assertNotIn("2016", text)
                self.assertIn("原有页脚", text)

    def test_formula_tokens_remain_distinct_and_missing_percentages_are_flagged(self):
        token, pattern = PaperTranslator.get_formular_placeholder(None, 17)
        self.assertEqual(token, "{v17}")
        self.assertIsNotNone(re.fullmatch(pattern, "{ v 17 }"))
        self.assertEqual(clean_inline_markers("The score is {v17}.", "得分为{v17}<b4>。"), "得分为{v17}。")
        original = "The number fell by ∼31% and duration by ≈61%."
        self.assertTrue(missing_approximate_percentages(original, "数量减少了%，用时减少了 61%。"))
        self.assertFalse(missing_approximate_percentages(original, "数量约减少31％，用时约减少61％。"))

    def test_marker_filter_preserves_real_styles_and_equations_per_paragraph(self):
        original = "Use <b1>bold</b1> with equation <b7>."
        answer = "使用<b1>粗体</b1>及公式<b7><b7>，结束<b81></b81>。"
        self.assertEqual(clean_inline_markers(original, answer), "使用<b1>粗体</b1>及公式<b7>，结束。")
        self.assertEqual(clean_inline_markers(original, "<b1>缺失结束标记"), "缺失结束标记")
        prompt = "Examples use <b89>bold</b89>.\n## Here is the input:\n" + json.dumps([
            {"id": 0, "input": original},
            {"id": 1, "input": "A plain paragraph."},
        ])
        reply = "```json\n" + json.dumps([
            {"id": 0, "output": answer},
            {"id": 1, "output": "<b1>一段正文</b1><b89>。"},
        ]) + "\n```"
        outputs = [row["output"] for row in json.loads(clean_llm_reply(prompt, reply))]
        self.assertEqual(outputs, ["使用<b1>粗体</b1>及公式<b7>，结束。", "一段正文。"])

    def test_assemble_checks_the_translated_side_and_keeps_literal_example_tags(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, translated, result = (root / name for name in ("en.pdf", "zh.pdf", "result.pdf"))
            with pymupdf.open() as document:
                page = document.new_page(width=270, height=200)
                page.insert_text((30, 55), "Literal code example <b23>.")
                document.save(source)
            for marker, fails in (("<b23>", False), ("<b89>", True)):
                with pymupdf.open() as document:
                    page = document.new_page(width=540, height=200)
                    page.insert_text((30, 55), "Original side ignored <b81>.")
                    page.insert_text((300, 55), "示例", fontname="china-s")
                    page.insert_text((340, 55), marker)
                    document.save(translated)
                if fails:
                    with self.assertRaisesRegex(JobError, "第 1 页"):
                        assemble(source, source, translated, {"chinese": result}, paired_input=True)
                else:
                    self.assertEqual(assemble(source, source, translated, {"chinese": result}, paired_input=True), (1, []))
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
                       cached={"bilingual": str(folder / "bilingual.pdf")})
            proc = subprocess.run([sys.executable, str(ROOT / "worker.py")], input=json.dumps(job),
                                  text=True, capture_output=True, timeout=45)
            self.assertEqual(proc.returncode, 0, proc.stdout[-900:])
            rebuilt = folder / "rebuilt"
            rebuilt.mkdir()
            job.update(work=str(rebuilt), outputs=["bilingual"],
                       cached={"chinese": str(cached / "chinese.pdf")})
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
                        self.assertNotRegex(page.get_text(), r"</?b\d+>")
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
