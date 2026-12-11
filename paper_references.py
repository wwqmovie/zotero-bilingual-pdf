"""Reflow merged, numbered bibliographies using the original page's columns."""

from collections import Counter, defaultdict
from dataclasses import dataclass
import re
import unicodedata

import pymupdf as pdf

from paper_tables import wrap_lines


HEADING = re.compile(r"(?:\d+(?:\.\d+)*[.)]?\s+)?(?:references|bibliography|literature cited)", re.I)
LABEL = re.compile(r"\[\s*([1-9]\d{0,3})\s*\]")
ARXIV_ID = re.compile(r"\barxiv[:：]\s*(\d{4})[.．\s]?(\d{4,5})(v\d+)?(?!\d)", re.I)
REFERENCE_WORD = re.compile(
    r"\bIn [A-Za-z][A-Za-z&-]*(?:, \d{4}\.)?"
    r"|(?:[A-Za-z0-9]+(?:[-./+:%][A-Za-z0-9]+)*%?|\S)[，。？！；：、,.!?;:)\]]*|\s+"
)


def line_text(line):
    return "".join(span["text"] for span in line["spans"]).strip()


def text_blocks(page, clip=None):
    return [
        [line for line in block["lines"] if line["dir"][0] > .99 and line_text(line)]
        for block in page.get_text("dict", clip=clip, flags=pdf.TEXTFLAGS_TEXT)["blocks"]
        if block["type"] == 0
    ]


def bounds(lines):
    area = pdf.Rect(lines[0]["bbox"])
    for line in lines[1:]:
        area |= pdf.Rect(line["bbox"])
    return area


def baseline(line):
    return max(line["spans"], key=lambda span: span["size"])["origin"][1]


@dataclass
class Reference:
    number: int
    lines: list

    @property
    def size(self):
        return max(span["size"] for span in self.lines[0]["spans"])


def source_references(document):
    """Require a separate bibliography heading followed by consecutive [n] labels."""
    columns = []
    found_heading = False
    expected = 1
    for page in document:
        if page.rotation:
            continue
        for lines in text_blocks(page):
            if not found_heading:
                heading = next((i for i, line in enumerate(lines) if HEADING.fullmatch(line_text(line))), None)
                if heading is None:
                    continue
                found_heading = True
                lines = lines[heading + 1:]
            labels = [(i, int(match[1])) for i, line in enumerate(lines)
                      if (match := LABEL.match(line_text(line)))]
            for (start, number), (end, _) in zip(labels, labels[1:] + [(len(lines), None)]):
                if number != expected:
                    return columns if expected >= 3 else []
                entry = Reference(number, lines[start:end])
                x, y = entry.lines[0]["bbox"][:2]
                previous = columns[-1][1][-1] if columns and columns[-1][0] == page.number else None
                if previous is None or abs(x - previous.lines[0]["bbox"][0]) > 2 * entry.size or y <= previous.lines[0]["bbox"][1]:
                    columns.append((page.number, []))
                columns[-1][1].append(entry)
                expected += 1
    return columns if expected >= 3 else []


def complete_reference_lines(entries, page_lines):
    # A citation can span several PDF text blocks. Use the source column and
    # consecutive baselines to collect continuations split by the text extractor.
    column = bounds([line for entry in entries for line in entry.lines])
    size = entries[0].size
    lines = sorted((line for line in page_lines
                    if line["bbox"][0] >= column.x0 - .5 and line["bbox"][2] <= column.x1 + size
                    and abs(max(span["size"] for span in line["spans"]) - size) <= .2 * size),
                   key=lambda line: (round(baseline(line), 1), line["bbox"][0]))
    for i, entry in enumerate(entries):
        label_line = entry.lines[0]
        first = baseline(label_line)
        end = baseline(entries[i+1].lines[0]) - .4 if i+1 < len(entries) else float("inf")
        last = first
        for line in lines:
            y = baseline(line)
            if y < first - .4:
                continue
            if y >= end or y - last > 1.8 * size:
                break
            if line not in entry.lines:
                entry.lines.append(line)
            last = y
        entry.lines[1:] = sorted(entry.lines[1:], key=lambda line: (round(baseline(line), 1), line["bbox"][0]))


def overlapping_lines(lines):
    # Font bounds from separate horizontal runs intersect when both translated
    # fragments are drawn at the same baseline and occupy the same x positions.
    rows = []
    for line in lines:
        spans = [span for span in line["spans"] if sum(char.isalpha() for char in span["text"]) >= 2]
        if spans:
            rows.append((spans[0]["origin"][1], min(s["bbox"][0] for s in spans), max(s["bbox"][2] for s in spans)))
    rows.sort()
    for i, (baseline, left, right) in enumerate(rows):
        for y, lo, hi in rows[i+1:]:
            if y - baseline > 1.4:
                break
            if min(right, hi) - max(left, lo) > 5:
                return True
    return False


def translation_by_reference(lines, entries):
    numbers = [entry.number for entry in entries]
    known = set(numbers)
    texts = [line_text(line) for line in lines]
    merged = any(match.start() > 0 and int(match[1]) in known for text in texts for match in LABEL.finditer(text))
    if not merged and not overlapping_lines(lines):
        return None
    text = "\n".join(texts)
    labels = [match for match in LABEL.finditer(text) if int(match[1]) in known]
    if [int(label[1]) for label in labels] != numbers or text[:labels[0].start()].strip():
        return None
    return [text[label.end():(labels[i+1].start() if i+1 < len(labels) else len(text))]
            for i, label in enumerate(labels)]


def reference_repairs(source, translated, paired=False):
    current = None
    for page_number, entries in source_references(source):
        page = translated[page_number]
        if page.rotation:
            continue
        if page_number != current:
            original = source[page_number]
            page_lines = [line for block in text_blocks(original) for line in block]
            translated_lines = [line for block in text_blocks(page) for line in block]
            current = page_number
        complete_reference_lines(entries, page_lines)
        shift = original.rect.width if paired else 0
        source_lines = [line for entry in entries for line in entry.lines]
        size = entries[0].size
        column = bounds(source_lines)
        clip = column + (shift - .8 * size, -.6 * size, shift + 1.5 * size, 1.2 * size)
        target_lines = []
        for line in translated_lines:
            rect = pdf.Rect(line["bbox"])
            if rect in clip:
                target_lines.append(line)
            elif (rect & clip).get_area() > .25 * rect.get_area():
                break
        else:
            translated_entries = translation_by_reference(target_lines, entries)
            if translated_entries:
                yield page_number, shift, column, bounds(target_lines), list(zip(entries, translated_entries))


def layout_entry(entry, text, column, font):
    original = " ".join(map(line_text, entry.lines))
    text = unicodedata.normalize("NFC", " ".join(text.split()))
    text = re.sub(r"\s+([.,:;。！？、，；：])", r"\1", text)
    # The PDF renderer can lose the dot inside an arXiv ID. Restore it only
    # when all digits and the version agree with the source entry.
    original_ids = {match.groups(): match[0] for match in ARXIV_ID.finditer(original)}
    text = ARXIV_ID.sub(lambda match: original_ids.get(match.groups(), match[0]), text)
    label = LABEL.match(original)
    numbers = r"\d+(?:[.,]\d+)*"
    if (not text or not label or Counter(re.findall(numbers, original[label.end():])) != Counter(re.findall(numbers, text))
            or any(not font.has_glyph(ord(c)) for c in text)):
        return None
    first = entry.lines[0]
    x = first["bbox"][0]
    label_text = f"[{entry.number}]"
    size = entry.size
    first_y = baseline(first)
    continuations = [line["bbox"][0] for line in entry.lines[1:] if baseline(line) > first_y + .4]
    indent = max(x + font.text_length(label_text, fontsize=size) + 2.5, min(continuations, default=x + size * 1.9))
    baselines = [first_y]
    for y in sorted(baseline(line) for line in entry.lines[1:]):
        if y - baselines[-1] > .4:
            baselines.append(y)
    for factor in (1, .94, .88):
        rows = wrap_lines(text, font, size * factor, column.x1 - indent, len(baselines), REFERENCE_WORD)
        if rows:
            return x, label_text, indent, baselines, size * factor, rows
    return None


def repair_references(source, translated, paired=False):
    by_page = defaultdict(list)
    for index, shift, column, target_box, entries in reference_repairs(source, translated, paired):
        by_page[index].append((shift, column, target_box, entries))
    if not by_page:
        return
    font = pdf.Font("cjk")
    for index, repairs in by_page.items():
        page = translated[index]
        for _, _, target_box, _ in repairs:
            page.add_redact_annot(target_box, fill=False)
        page.apply_redactions(images=0, graphics=0)
        writer = pdf.TextWriter(page.rect)
        for shift, column, _, entries in repairs:
            for entry, text in entries:
                layout = layout_entry(entry, text, column, font)
                if layout is None:
                    area = bounds(entry.lines) + (-.1, -.1, .1, .1)
                    page.show_pdf_page(area + (shift, 0, shift, 0), source, index, clip=area)
                    continue
                x, label, indent, baselines, size, rows = layout
                writer.append((x + shift, baselines[0]), label, font=font, fontsize=size)
                for y, row in zip(baselines, rows):
                    writer.append((indent + shift, y), row, font=font, fontsize=size)
        if writer.text_rect:
            writer.write_text(page, color=(0, 0, 0))
