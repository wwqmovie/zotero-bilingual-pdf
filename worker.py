"""One translation job per process. The API credential arrives only on stdin."""

import asyncio
import json
import logging
import os
from pathlib import Path
import re
import site
import sys
from urllib.parse import urlsplit
from collections import Counter
from contextlib import ExitStack
from io import BytesIO
from itertools import groupby
from math import ceil, floor

ENGINE = Path(sys.executable).resolve().parent.parent
site.addsitedir(str(ENGINE / "site-packages"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("LOKY_MAX_CPU_COUNT", str(min(4, os.cpu_count() or 1)))

import httpx
import openai
import pymupdf
from PIL import Image, ImageDraw
from babeldoc.format.pdf.document_il.utils.formular_helper import is_formulas_font
from babeldoc.translator.translator import BaseTranslator, set_translate_rate_limiter
from paper_tables import TableLayout, repair_tables


class JobError(Exception):
    pass


NEWCM_TEXT = re.compile(r"NewCM(?:Sans)?\d+(?:[-_](?:Book|Regular|Bold|Italic|Oblique|Slanted|Medium)+)?", re.I)
ENCODING_SUFFIX = re.compile(r"-Identity-[HV]$", re.I)
FUNCTION_WORDS = frozenset(
    "a an the and are as at after before between by during for from has have in into is of "
    "on or over that these this through to under was were which with".split()
)


def face_name(name):
    return ENCODING_SUFFIX.sub("", name.lstrip("/").rsplit("+", 1)[-1])


def prose_line(text):
    words = re.findall(r"\b[a-z]+\b", text.lower())
    return (len(words) >= 7 and len(FUNCTION_WORDS.intersection(words)) >= 2
            and not re.search(r"[=<>;{}\\_^|∫∑√]|//|^\s*#", text))


def prose_in_formula_faces(doc, by_page, candidates):
    # Two different lines of connected prose are evidence. Isolated figure labels,
    # equation variables and code snippets do not qualify.
    seen = {}
    confirmed = set()
    for i, names in enumerate(by_page):
        pending = (candidates & names) - confirmed
        if not pending:
            continue
        blocks = doc[i].get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]
        for block in blocks:
            for line in block.get("lines", []):
                spans = line["spans"]
                for face, run in groupby(spans, key=lambda s: face_name(s["font"]).lower()):
                    if face not in pending:
                        continue
                    text = " ".join("".join(s["text"] for s in run).split())
                    if prose_line(text):
                        if face in seen and seen[face] != text:
                            confirmed.add(face)
                            pending.remove(face)
                        else:
                            seen[face] = text
    return confirmed


def normalize_text_fonts(doc):
    faces = {}
    by_page = []
    for i in range(len(doc)):
        names = {face_name(f[3]) for f in doc.get_page_fonts(i, full=True) if f[1] not in ("n/a", "")}
        faces.update((name.lower(), name) for name in names)
        by_page.append({name.lower() for name in names})
    # BabelDOC 0.7.1 treats all NewCM families as math (upstream #613). Keep
    # the fix for short headings and also detect unfamiliar faces used for prose.
    aliases = {key: re.sub("NewCM", "PaperText", name, count=1, flags=re.I)
               for key, name in faces.items() if NEWCM_TEXT.fullmatch(name)}
    suspect = {key for key, name in faces.items() if key not in aliases and is_formulas_font(name, None)}
    for index, key in enumerate(sorted(prose_in_formula_faces(doc, by_page, suspect))):
        style = "".join(re.findall(r"Bold|Italic|Oblique|Slanted", faces[key], re.I))
        aliases[key] = f"PaperTextFace{index}-{style or 'Regular'}"
    if not aliases:
        return False
    for xref in range(1, doc.xref_length()):
        _, kind = doc.xref_get_key(xref, "Type")
        if kind not in ("/Font", "/FontDescriptor"):
            continue
        key = "BaseFont" if kind == "/Font" else "FontName"
        _, current = doc.xref_get_key(xref, key)
        alias = aliases.get(face_name(current).lower())
        if alias:
            prefix = current.rsplit("+", 1)[0] + "+" if "+" in current else "/"
            suffix = ENCODING_SUFFIX.search(current)
            doc.xref_set_key(xref, key, prefix + alias + (suffix.group() if suffix else ""))
    return True


def emit(kind, **data):
    # ASCII keeps the JSON stream independent of the Windows console encoding.
    print(json.dumps({"type": kind, **data}, ensure_ascii=True), flush=True)


class PaperTranslator(BaseTranslator):
    name = "zotero-paper-v1"

    def __init__(self, job):
        super().__init__("en", "zh", ignore_cache=False)
        self.model = job["model"]
        host = urlsplit(job["baseURL"]).hostname
        loopback = host in {"localhost", "127.0.0.1", "::1"}
        self.extra_body = {"thinking": {"type": "disabled"}} if host == "api.deepseek.com" else None
        self.client = openai.OpenAI(
            api_key=job["key"],
            base_url=job["baseURL"],
            http_client=httpx.Client(timeout=90, follow_redirects=False, trust_env=not loopback),
            max_retries=2,
        )
        self.add_cache_impact_parameters("model", self.model)
        self.add_cache_impact_parameters("endpoint", job["baseURL"])
        self.failure = None

    def request(self, messages):
        if self.failure:
            raise JobError(self.failure)
        try:
            response = self.client.chat.completions.create(model=self.model, messages=messages, extra_body=self.extra_body)
        except openai.APIStatusError as exc:
            messages_by_status = {
                400: "接口拒绝了请求，请确认模型支持 Chat Completions。",
                401: "API 密钥验证失败，请检查密钥和 API 地址。",
                402: "这个 API 账户的可用余额不足，请检查所选服务的余额。",
                403: "当前 API 账号无权调用所选模型。",
                404: "API 地址或模型不存在，请核对接口地址和模型名称。",
                429: "API 额度不足或请求受限，请检查额度后重试。",
            }
            self.failure = messages_by_status.get(exc.status_code, f"API 返回 HTTP {exc.status_code}。")
            raise JobError(self.failure) from None
        except openai.APIConnectionError:
            self.failure = "连接 API 失败或超时，请检查地址、网络和代理。"
            raise JobError(self.failure) from None
        if not response.choices or not isinstance(response.choices[0].message.content, str) or not response.choices[0].message.content.strip():
            self.failure = "模型没有返回翻译文字。"
            raise JobError(self.failure)
        if response.choices[0].finish_reason == "length":
            self.failure = "模型输出被截断，请换用支持更长输出的模型。"
            raise JobError(self.failure)
        return response.choices[0].message.content.strip()

    def do_translate(self, text, rate_limit_params=None):
        return self.request([
            {"role": "system", "content": "Translate academic English into Simplified Chinese. Preserve numbers, equations, citations and markup. Return the translation only."},
            {"role": "user", "content": text},
        ])

    def do_llm_translate(self, text, rate_limit_params=None):
        # BabelDOC supplies its own structured prompt with paragraph IDs and formula markers.
        if text is None:
            return None
        return self.request([{"role": "user", "content": text}])


def reconstruct_scan(page, converted, tessdata):
    # OCR PDFs normally keep the English ink in the bitmap. Separate it from the
    # artwork so replacing the text layer also replaces the visible English.
    dpi = max(12, min(250, int(72 * 3300 / max(page.rect.width, page.rect.height))))
    pixels = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csRGB, alpha=False)
    with pymupdf.open("pdf", pixels.pdfocr_tobytes(language="eng", tessdata=str(tessdata))) as ocr:
        recognized = ocr[0]
        words = recognized.get_text("words")
        if not words:
            converted.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
            return
        image = Image.frombytes("RGB", (pixels.width, pixels.height), pixels.samples)
        canvas = ImageDraw.Draw(image)
        ix, iy = image.width / recognized.rect.width, image.height / recognized.rect.height
        padding = max(1, round(dpi / 84))
        for x0, y0, x1, y1, *_ in words:
            x0, y0 = max(0, floor(x0 * ix) - padding), max(0, floor(y0 * iy) - padding)
            x1, y1 = min(image.width - 1, ceil(x1 * ix) + padding), min(image.height - 1, ceil(y1 * iy) + padding)
            if x1 < x0 or y1 < y0:
                continue
            # The predominant colour above and below each word also works on coloured paper.
            edge = [image.getpixel((x, y)) for x in range(x0, x1 + 1, max(1, (x1 - x0) // 20)) for y in (y0, y1)]
            canvas.rectangle((x0, y0, x1, y1), fill=Counter(edge).most_common(1)[0][0])
        buffer = BytesIO()
        image.save(buffer, format="PNG")
        clean = converted.new_page(width=page.rect.width, height=page.rect.height)
        clean.insert_image(clean.rect, stream=buffer.getvalue())
        px, py = clean.rect.width / recognized.rect.width, clean.rect.height / recognized.rect.height
        for block in recognized.get_text("dict", flags=pymupdf.TEXTFLAGS_TEXT)["blocks"]:
            for line in block.get("lines", []):
                text = "".join(span["text"] for span in line["spans"]).strip()
                if not text:
                    continue
                x0, y0, x1, y1 = line["bbox"]
                width = pymupdf.get_text_length(text, fontname="helv", fontsize=1)
                size = min((x1 - x0) * px / max(width, 0.01), (y1 - y0) * py)
                if size > 0:
                    clean.insert_text((x0 * px, y1 * py - 0.12 * size), text, fontname="helv", fontsize=size)


def searchable_input(source, work):
    with pymupdf.open(source) as doc:
        if doc.needs_pass:
            raise JobError("此 PDF 需要打开密码，请先保存一份可打开的副本。")
        scans = set()
        for page in doc:
            page_area = max(1, page.rect.get_area())
            if any(pymupdf.Rect(img["bbox"]).get_area() > page_area * 0.48 for img in page.get_image_info()):
                visible = sum(len(span["chars"]) for span in page.get_texttrace()
                              if span["type"] in (0, 1) and span["opacity"] > 0.1)
                if visible < 35:
                    scans.add(page.number)
        renamed = normalize_text_fonts(doc)
        if not scans and not any(page.rotation for page in doc):
            if not renamed:
                return source
            normalized = work / "text-input.pdf"
            doc.save(normalized, deflate=True)
            return normalized
        tessdata = ENGINE.parent / "tessdata"
        if scans and not (tessdata / "eng.traineddata").is_file():
            raise JobError("检测到英文扫描页，缺少 OCR 语言文件，请重新运行 install-engine.ps1。")
        ocr_file = work / "searchable-input.pdf"
        with pymupdf.open() as converted:
            for page in doc:
                if page.number not in scans:
                    converted.insert_pdf(doc, from_page=page.number, to_page=page.number)
                    if converted[-1].rotation:
                        converted[-1].remove_rotation()
                    continue
                emit("progress", percent=3, stage=f"识别扫描页 {page.number + 1} / {len(doc)}")
                reconstruct_scan(page, converted, tessdata)
            converted.save(ocr_file, deflate=True)
    return ocr_file


def assemble(original, searchable, translated, targets, paired_input=False):
    chinese = re.compile(r"[\u3400-\u9fff]")
    translated_pages = 0
    review = []
    with (pymupdf.open(original) as left, pymupdf.open(searchable) as text_source,
          pymupdf.open(translated) as right, ExitStack() as stack):
        if len(left) != len(right) or not len(left):
            raise JobError("译文页数与原文不一致，已停止保存附件。")
        documents = {name: stack.enter_context(pymupdf.open()) for name in targets}
        # show_pdf_page embeds vector page content. Flatten visible PDF annotations
        # into this in-memory source copy so printed highlights are kept on the left.
        if "bilingual" in documents and (left.has_annots() or left.is_form_pdf):
            left.bake(annots=True, widgets=True)
        # Finish editing the source PDFs before the first graft. MuPDF reuses the
        # import map on later pages, so adding objects mid-import can invalidate it.
        for en in left:
            if en.rotation:
                en.remove_rotation()
        clips = [None] * len(right)
        for index, zh in enumerate(right):
            if zh.rotation:
                zh.remove_rotation()
            if paired_input:
                zh_clip = pymupdf.Rect(zh.rect.width / 2, 0, zh.rect.width, zh.rect.height)
                # Remove the left-side objects before importing the translated page.
                # A visual crop alone leaves the original resources embedded.
                zh.clip_to_rect(zh_clip)
                clips[index] = zh_clip
        for index, (en, zh) in enumerate(zip(left, right)):
            w, h = en.rect.width, en.rect.height
            zh_clip = clips[index]
            for name, document in documents.items():
                offset = w if name == "bilingual" else 0
                page = document.new_page(width=w + offset, height=h)
                if offset and en.get_contents():
                    page.show_pdf_page(pymupdf.Rect(0, 0, w, h), left, index)
                if zh.get_contents():
                    page.show_pdf_page(pymupdf.Rect(offset, 0, offset + w, h), right, index, clip=zh_clip)
            if chinese.search(zh.get_text(clip=zh_clip)):
                translated_pages += 1
            elif len(re.findall(r"[A-Za-z]{3,}", text_source[index].get_text())) >= 15:
                review.append(index + 1)
        if not translated_pages:
            raise JobError("生成的译文未检测到中文，请检查模型输出或原文的文字识别结果。")
        outline = left.get_toc()
        title = left.metadata.get("title") or original.stem
        for name, document in documents.items():
            if outline:
                document.set_toc(outline)
            suffix = "EN-ZH" if name == "bilingual" else "ZH"
            document.set_metadata({"title": f"{title} | {suffix}"})
            document.save(targets[name], garbage=3, deflate=True)
    return translated_pages, review


def matches_source(source, translation, paired):
    width_factor = 2 if paired else 1
    return 0 < len(source) == len(translation) and not translation.needs_pass and all(
        abs(page.rect.width - width_factor * original.rect.width) <= .1
        and abs(page.rect.height - original.rect.height) <= .1
        for original, page in zip(source, translation)
    )


def reuse_output(source, cached, targets):
    if not cached:
        return False
    path = Path(cached["path"])
    paired = cached["format"] == "bilingual"
    try:
        with pymupdf.open(source) as original, pymupdf.open(path) as translation:
            if original.needs_pass or not matches_source(original, translation, paired):
                return False
        emit("progress", percent=75, stage="正在从已有译本生成 PDF")
        count, review = assemble(source, source, path, targets, paired_input=paired)
    except (pymupdf.FileNotFoundError, pymupdf.FileDataError, JobError):
        return False
    emit("result", translatedPages=count, review=review, tables=0)
    return True


def upgrade_pair(path, original, searchable, work, layout, translator, targets):
    if not path or not Path(path).is_file():
        return False
    try:
        pair = pymupdf.open(path)
    except (OSError, RuntimeError):
        return False
    with pair, pymupdf.open(searchable) as source:
        if not matches_source(source, pair, paired=True):
            return False
        emit("progress", percent=18, stage="复用原有正文译文，识别原表格")
        layout.detect(source)
        emit("progress", percent=62, stage="按单元格翻译并排列表头")
        count = repair_tables(source, pair, layout.boxes, translator.request, paired=True)
        intermediate = work/"tables-paired.pdf"
        pair.save(intermediate,garbage=4,deflate=True)
    # PDF text cleaning can affect a whole page. Always rebuild the English half from its original.
    translated, review = assemble(original, searchable, intermediate, targets, paired_input=True)
    emit("result", translatedPages=translated, review=review, tables=count, upgraded=True)
    return True


async def translate(job, translator, targets):
    from babeldoc.format.pdf.high_level import async_translate
    from babeldoc.format.pdf.translation_config import TranslationConfig, WatermarkOutputMode

    source = Path(job["input"])
    work = Path(job["work"])
    searchable = searchable_input(source, work)
    layout = TableLayout()
    if upgrade_pair(job.get("previousPair"), source, searchable, work, layout, translator, targets):
        return
    config = TranslationConfig(
        translator=translator, input_file=searchable, lang_in="en", lang_out="zh",
        doc_layout_model=layout, output_dir=work, working_dir=work / "layout",
        no_dual=True, no_mono=False, watermark_output_mode=WatermarkOutputMode.NoWatermark,
        auto_enable_ocr_workaround=True,
        auto_extract_glossary=False, save_auto_extracted_glossary=False,
        qps=3, pool_max_workers=3, report_interval=0.6, use_rich_pbar=False,
    )
    set_translate_rate_limiter(3)
    mono = None
    async for event in async_translate(config):
        if translator.failure:
            config.cancel_translation()
            raise JobError(translator.failure)
        if event["type"] == "error":
            detail = str(event.get("error", "")).replace(job["key"], "•••")[:160]
            raise JobError("排版引擎未能处理此 PDF。" + detail)
        if event["type"].startswith("progress"):
            progress = int(5 + 0.89 * event.get("overall_progress", 0))
            emit("progress", percent=progress, stage=str(event.get("stage", "处理文档")))
        if event["type"] == "finish":
            result = event["translate_result"]
            mono = result.no_watermark_mono_pdf_path or result.mono_pdf_path
            break
    if not mono or not Path(mono).is_file():
        raise JobError("排版引擎未生成译文 PDF。")
    emit("progress", percent=95, stage="按原表格边界排版，保留数值和缩写")
    with pymupdf.open(searchable) as en, pymupdf.open(mono) as zh:
        tables = repair_tables(en, zh, layout.boxes, translator.request)
        if tables:
            mono = work/"tables-mono.pdf"
            zh.save(mono,garbage=4,deflate=True)
    emit("progress", percent=98, stage="正在生成 PDF 并核对页数")
    count, review = assemble(source, searchable, mono, targets)
    emit("result", translatedPages=count, review=review, tables=tables)


def main():
    job = json.loads(sys.stdin.buffer.readline())
    logging.disable(logging.CRITICAL)
    test = job["action"] == "test"
    if not test:
        formats = job.get("outputs", ["bilingual"])
        if not isinstance(formats, list) or not formats or any(name not in ("bilingual", "chinese") for name in formats):
            raise JobError("不支持所选的 PDF 输出格式。")
        targets = {name: Path(job["work"]) / (name + ".pdf") for name in formats}
        emit("progress", percent=1, stage="正在读取 PDF")
        if reuse_output(Path(job["input"]), job.get("cached"), targets):
            return
    translator = PaperTranslator(job)
    try:
        if test:
            answer = translator.do_translate("Water reflects light.")
            if not re.search(r"[\u3400-\u9fff]", answer):
                raise JobError("API 已响应，但模型未返回中文译文。")
            emit("result", ok=True)
        else:
            asyncio.run(translate(job, translator, targets))
    finally:
        translator.client.close()


if __name__ == "__main__":
    try:
        main()
    except JobError as exc:
        emit("error", message=str(exc))
        sys.exit(1)
    except Exception as exc:
        # Exceptions from SDKs can contain requests or credentials. Do not emit their repr.
        emit("error", message=f"本地引擎出错（{type(exc).__name__}）。请检查 PDF 及引擎安装。")
        sys.exit(1)
