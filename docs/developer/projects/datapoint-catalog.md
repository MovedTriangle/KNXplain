# KNX Datapoint Catalog

KNXplain contains a shared reference catalog from the PDF
**03_07_02 Datapoint Types v02.02.01 AS.pdf**, which the user provided. The
unchanged PDF and the derived reference data ship as package resources
under `knxplain/devices/data/`. No copy is made per project.

## Source and Scope

- KNX Association, Interworking, Datapoint Types, version 02.02.01 AS.
- 251 PDF pages. The printed page numbers match the PDF pages.
- SHA-256: `72f924a6c793314d1e20573d71f697f07ce76072525b80c53ee0f68e3b7190af`.
- 453 identifiers in the overview on pages 17–25.
- All 453 identifiers have a location in the definition tables.
- In addition, **249.600** is defined on page 192: together **454 types**.
- 35 editorial German short texts supplement the English norm statements,
  in particular for the types currently used on group addresses.

The scope refers to exactly this edition. Later KNX additions and
manufacturer-specific types are therefore not fully covered. The existing
unknown project DPTs, or those given only as a main type, are not completed or
guessed. Project files and devices stay unchanged.

## Table Check and Limits

The overview was read with two different PDF readers:
PyMuPDF 1.28.2 and pdfplumber 0.11.10. Their sets of the 453 identifiers match
exactly. The definition tables of all pages 26–251 were also searched for
ID rows. A rerun with PyMuPDF 2.2 and pdfplumber 0.11.11 found the same 453
identifiers and the same definition rows. PyMuPDF 2 needs the table search
without its layout model, because that model drops or merges 68 definition rows.
PyMuPDF 2 also keeps the `_` character in names, for example `DPT_Switch`. Wrapped names and formats are merged by their column positions, not by
arbitrary text order.

Non-empty header and data cells that clearly match each other give a named
field. Other table fields stay unnamed. For merged cells, no column meaning is
invented. The raw cells remain viewable. For shared fields, bit layouts,
formulas and footnotes, the entries refer to the unchanged original pages.
This reference data is **not a machine-readable, complete schema of all
encoding rules**.

The page images 26, 32, 39, 40, 58, 115 and 192 were compared specifically with
the text and table results. This is a visual spot check. It is not a claim of a
manual cell-by-cell check of all 251 pages.

Documented anomalies:

| DPT | Location | Handling |
| --- | --- | --- |
| 249.600 | Page 192, §6.16 | Missing in the index, added from the definition. The format heading says "4 octet", but the bit layout and fields show six octets. Not corrected silently. |
| 201.105 | Index p. 22, definition p. 135 | `EnablH/Cstage` versus `EnableH/Cstage`. Both spellings remain traceable. |
| 205.103 | Index p. 23, definition p. 143 | `HVACAirQualiRel` versus `HVACAirQualRel`. Deviation documented. |
| 31.101 | Page 130 | Intended only for encoding parameter values, explicitly not for runtime communication. |
| 9.024 / 14.056 | Pages 40 and 46 | kW with KNX-F16 versus W with IEEE-754-F32. No equating through similar names or a shared category. |

Further normative notes and possible source errors must be checked in the
original. No complete conformance or error-freedom certification is claimed.

## Reference Is Not Codec Support

`devices/datapoint_catalog.py` loads the data independently of the project. The
HTTP API provides it under `GET /api/datapoint-types`. The original PDF is
available under `GET /api/datapoint-types/source`. Both calls read only local
data.

The API determines separately whether the installed xknx version offers a codec
for the **exact** identifier. In the checked state with xknx 4.1.1, these are
283 of 454 reference types. This is not complete test evidence for these codecs.
No new decoders, encoders, unit conversions or automatic conversions between
different DPTs are created. No new control options or device releases arise
either.

The interface shows the catalog as a reference. DPT references on links lead to
the exact type. A main type entry such as `9` shows only the family. An unknown
sub-identifier gets no neighboring definition. English norm fields and German
editorial explanations are kept separate.

## Reproducible Check

The tool [review_datapoint_pdf.py](../../../scripts/offline/review_datapoint_pdf.py)
creates a new review set from the original PDF, identifiers, tables, page texts
and page images. It checks the source checksum and the agreement of both
readers. It does not publish the application catalog automatically and does not
overwrite existing evidence.

```sh
uv sync --extra dev --extra tools
.venv/bin/python scripts/offline/review_datapoint_pdf.py --help
.venv/bin/python scripts/offline/review_datapoint_pdf.py --source "/Pfad/03_07_02 Datapoint Types v02.02.01 AS.pdf" --output /tmp/knxplain-dpt-review-neu
.venv/bin/python -m pytest -q tests/cross_cutting/test_datapoint_catalog.py tests/cross_cutting/test_datapoint_types.py
.venv/bin/python -m pytest -q -m research tests/cross_cutting/test_datapoint_pdf_review.py
```

The optional PDF readers are needed only for the source check. The application
uses neither a PDF parser nor OCR at runtime. New independent regression tests
cover, among other things, these points: the source, completeness of the
identifiers and Boolean meanings. They also cover temperature columns, watt
versus kilowatt, variable and composite types and incomplete identifiers. The protected specification test set was not
changed.

## Legend in the Interface

The tables use `<abbr title="…">` for these items. Usage categories such as `G`
and `FB`. Format characters such as `B1`, `U16` and `F32`. Units. Abbreviations
such as `PDT`, `Resol.`, `MSB` and `LSB`. The same notation can mean something
different depending on the column. `A` in the format is a character field, as a
unit it is ampere. `S` in the format is the sign, as a unit it is siemens.
For acceleration, `ms-2` from the source does not mean millisecond.

A collapsible legend supplements the hover texts with spelled-out explanations
and source references to pages 14 and 15. The small field name `b` is explained
separately from the format character `B`. For application abbreviations that
the source does not spell out, such as `FOCI` and `VAC`, no long form is
invented.
