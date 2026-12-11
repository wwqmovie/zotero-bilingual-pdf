"""Build the Zotero XPI with the Python standard library."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
import json

root = Path(__file__).resolve().parent
version = json.loads((root / "manifest.json").read_text(encoding="utf-8"))["version"]
target = root / "dist" / f"bilingual-paper-{version}.xpi"
target.parent.mkdir(exist_ok=True)
files = [root / name for name in ("manifest.json", "bootstrap.js", "batch.xhtml", "batch.css",
                                  "preferences.xhtml", "preferences.css", "worker.py", "paper_tables.py", "paper_references.py")]
with ZipFile(target, "w", ZIP_DEFLATED) as archive:
    for path in files + sorted((root / "locale").rglob("*.ftl")):
        archive.write(path, path.relative_to(root))
print(target)
