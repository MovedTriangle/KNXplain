# Stable offline test data

`evidence/` contains historical inputs for regression tests. The subpaths
`archives/`, `projects/haus/`, and `samples/` hold the original archives, the house project and samples.
`tests/fixture_data.py` resolves them relative to the test directory and never
falls back to the live directories of the same name.

`evidence/manifest.json` records each copied file's source, SHA-256, and size.
The captures were copied locally on November 10, 2026. The archives, XML, and
raw captures retain their original bytes.

The expected-value tables in `ets-rules/` were derived on November 12, 2026,
from the ETS analysis. Tests use the tables
to check KNXplain's own code. The original ETS DLLs and analysis scripts are not
part of the fixtures.

The fixtures exclude logs, history directories, and executable installers.
`projects/haus/project-v5.json` is the house project in format 5. Its device
records are in `projects/haus/device-profiles/` and were derived from the
earlier `project-v4.json`. Tests use this historical baseline and edit only
temporary copies. The fixtures may contain private building data and
manufacturer files and are intended for local use.

The application currently reads project format 6. In `tests/fixture_data.py`,
`current_project_document()`, `current_project()`, and `current_project_file()`
build a current test project with empty address areas and function units
from the original version 5 document. The conversion runs in the test
process or on a temporary working copy. The application rejects version 5.
The original profiles, raw captures, and manifest checksums are preserved.
`fixture_path()` always returns a path to the original bytes.

The application reads offline image format 11. The historical offline
archives under `evidence/archives/` and `specification/` contain older images
(formats 5 and 7). The `current_*` helpers in `tests/fixture_data.py` rebuild
the image from the original capture and product file during testing. The
rebuilt archive lives in a temporary directory, preserving the original
fixtures and manifest.

Check the fixture bytes with
`python -m pytest -q tests/cross_cutting/test_fixture_data.py`.
Verify profile and partial programming evidence with
`scripts/verification/verify_offline_programming.py`.

The synthetic mask reader vectors cover protocol behavior independently of
the original evidence. [Mask reader vectors](mask-readers/README.md)

The synthetic offline programming archives cover each mask family.
`tests/family_evidence.py` generates them with a separate
`families/manifest.json`. The historical `evidence/manifest.json` tracks
only copies of earlier captures. [Family cases](evidence/families/README.md)

The function project is a synthetic format 6 fixture for roles, function
blocks, and consumers on multiple floors. It contains no manufacturer
files, bus captures, or bus connection. [Function project](function-addressing/README.md)

`downloader/cases.json` defines cases for five manufacturers. The matrix
references original archives under `evidence/` verified against the
manifest. These cases reproduce parameter blockers, resources, and load
procedures from existing data.
