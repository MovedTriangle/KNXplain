"""Produce a review bundle for the fixed KNX DPT PDF; never publish a catalog.

Optional review-only dependencies: pymupdf, pdfplumber. No bus or project access.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

SOURCE_SHA256 = "72f924a6c793314d1e20573d71f697f07ce76072525b80c53ee0f68e3b7190af"
DPT_ID = re.compile(r"^[0-9]{1,5}\.[0-9]{3,5}$")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help="Original KNX PDF v02.02.01 AS")
    parser.add_argument("--output", required=True, type=Path, help="New review directory; must not exist")
    args = parser.parse_args()
    # The fixed coordinates and page ranges are valid only for this exact edition.
    digest = hashlib.sha256(args.source.read_bytes()).hexdigest()
    if digest != SOURCE_SHA256:
        parser.error("Source SHA-256 does not match the reviewed PDF edition; review layout first.")
    if args.output.exists():
        parser.error("Output directory already exists; choose a fresh review directory.")
    try:
        import pymupdf
        import pdfplumber
    except ImportError:
        parser.error("Install the review-only extra first: uv sync --extra tools")
    document = pymupdf.open(args.source)
    if len(document) != 251:
        parser.error("Expected 251 PDF pages.")
    index = {}
    for number in range(17, 26):
        words = document[number - 1].get_text("words")
        anchors = sorted((word for word in words if word[0] < 120 and DPT_ID.fullmatch(word[4])), key=lambda word: word[1])
        for offset, anchor in enumerate(anchors):
            end = anchors[offset + 1][1] - .5 if offset + 1 < len(anchors) else 775
            row = [word for word in words if anchor[1] - .4 <= word[1] < end]
            def text(left, right):
                return "".join(word[4] for word in sorted((word for word in row if left <= word[0] < right), key=lambda word: (round(word[1], 1), word[0])))
            name = text(325, 595)
            if not name.startswith("DPT_") or anchor[4] in index:
                raise ValueError(f"Ambiguous overview row on page {number}: {anchor[4]}")
            index[anchor[4]] = {"id": anchor[4], "name": name, "format": text(145, 325), "overview_page": number, "definitions": []}
    with pdfplumber.open(args.source) as independent:
        independent_ids = []
        for page in independent.pages[16:25]:
            text = page.crop((70, 85, 145, 780)).extract_text() or ""
            independent_ids.extend(re.findall(r"(?m)^\s*([0-9]{1,5}\.[0-9]{3,5})\s*$", text))
    if len(independent_ids) != 453 or set(independent_ids) != set(index):
        raise ValueError("Independent overview extractors disagree; do not publish.")
    args.output.mkdir(parents=True)
    (args.output / "pages").mkdir()
    tables, extra = [], []
    for number, page in enumerate(document, 1):
        (args.output / "pages" / f"{number:03}.txt").write_text(page.get_text(sort=True), encoding="utf-8")
        if number < 26:
            continue
        # PyMuPDF 2 gates ruled tables by its layout model by default, which drops or merges 68 definition rows.
        for table_number, table in enumerate(page.find_tables(use_layout=False).tables):
            rows = table.extract()
            tables.append({"page": number, "index": table_number, "bbox": list(table.bbox), "rows": rows})
            for row_number, row in enumerate(rows):
                first = next((cell for cell in row if cell), "")
                if not DPT_ID.fullmatch(first.strip()) or not any("DPT" in (cell or "") for cell in row):
                    continue
                definition = {"page": number, "table": table_number, "row": row_number, "cells": row}
                if first in index:
                    index[first]["definitions"].append(definition)
                else:
                    extra.append({"id": first, **definition})
    missing = [entry["id"] for entry in index.values() if not entry["definitions"]]
    result = {"source_sha256": digest, "overview_entries": len(index), "independent_overview_match": True,
              "entries": list(index.values()), "extra_definitions": extra, "missing_definitions": missing,
              "tool_versions": {"pymupdf": pymupdf.VersionBind, "pdfplumber": pdfplumber.__version__},
              "note": "Review candidate only. Merged cells, footnotes, name differences and source inconsistencies need review against rendered pages. No codec is generated."}
    (args.output / "inventory.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (args.output / "tables.json").write_text(json.dumps(tables, ensure_ascii=False) + "\n", encoding="utf-8")
    for number in (26, 32, 39, 40, 58, 115, 130, 135, 143, 192):
        document[number - 1].get_pixmap(matrix=pymupdf.Matrix(1.4, 1.4)).save(args.output / f"page-{number:03}.png")
    print(json.dumps({"overview_entries": len(index), "missing_definitions": missing, "extra_definition_ids": sorted({row["id"] for row in extra}), "output": str(args.output)}, ensure_ascii=False))
    if missing:
        raise SystemExit("Incomplete review bundle: missing definitions.")


if __name__ == "__main__":
    main()
