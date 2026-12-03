# Synthetic offline cases by mask family

The cases use synthetic data, with no bus capture, hardware, or ETS export.
`tests/family_evidence.py` generated them on November 14, 2026, and regenerated
them in image format 11 on November 29, 2026.

```bash
PYTHONPATH=src:tests .venv/bin/python tests/family_evidence.py --output <new-directory>
```

Each offline programming archive (`package_image`) contains a synthetic
application, a reading from a synthetic test peer, and the image built from
that reading. The builders live in `tests/family_products.py`,
`tests/family_archives.py`, and `tests/mask_peers.py`.

The archives use the mask definitions. For coupler `0910`, the synthetic
`coupler-0910-mask.xml` contains only the filter table steps from the ETS
procedure. The generator, tests, and verifier add it to a temporary master
data store (`tests/coupler_fixtures.py`). The manifest records its SHA-256
as `mask_sha256`.

| Archive | Family | Mask | Table change |
| --- | --- | --- | --- |
| `system1-tp-0012.zip` | System 1 TP, dynamic tables | 0012 | Links and flags |
| `system1-pl-1012.zip` | System 1 PL, responder bit | 1012 | Links and flags |
| `system2-static-0020.zip` | System 2, static tables | 0020 | Links and flags |
| `system2-dynamic-0021.zip` | System 2, dynamic tables | 0021 | Links and flags |
| `system7-0701.zip` | System 7, memory load controls | 0701 | Links |
| `systemb-27b0.zip` | System B variant, mask procedure | 27B0 | None |
| `system300-legacy.zip` | System 300, memory tables | 0300 (descriptor 00) | Links and flags |
| `system300-property.zip` | System 300, property tables | 0300 (descriptor 01) | Links and flags |
| `coupler-0910.zip` | Line coupler, filter table | 0910 (synthetic) | Filter table |

`manifest.json` records the SHA-256 and size of each archive. The ZIP bytes
include timestamps, so regenerating an archive can change its checksum even
when its content is equivalent. `tests/cross_cutting/test_family_evidence.py`
checks the checksums and content. Generate new cases in a new directory and
preserve existing archives.

`scripts/verification/verify_offline_programming.py` runs each case locally
and compares a fresh reading with the image. Its output documents simulation
results only.
