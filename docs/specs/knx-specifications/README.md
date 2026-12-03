# KNX Specifications and Source Evidence

This folder collects the sources, audit reports, and evidence that knxplain uses to check its rules against the KNX standard and ETS6.

Files in reading order:

1. [knx-specification-audit.md](knx-specification-audit.md): Source comparison and KNX/ETS specification tests.
2. [knx-specification-gaps.md](knx-specification-gaps.md): Specification Gap Register with ten KNX/ETS audit points.
3. [knx-mask-flag-specification-audit.md](knx-mask-flag-specification-audit.md): Audit report on mask and flag processes against the KNX standard v3.0.0.
4. [knx-download-specification-research.md](knx-download-specification-research.md): Research on the KNX/ETS download in the official specifications.
5. [knx-capacity-property-detection.md](knx-capacity-property-detection.md): Property evidence and communication path for the capacity.
6. [pid27-recipe-trace.md](pid27-recipe-trace.md): Ten recipe bytes traced from PID27 to the property wire boundary.
7. [calimero-research.md](calimero-research.md): Calimero comparison for the open KNXplain points.
8. [python-recipe-export.md](python-recipe-export.md): XML export and comparison in Python, without a C# build and the ETS SDK.

Subfolders:

- `data/`: JSON requirement matrices and evidence. They are audit bases and not prose.
- `sources/`: KNX specifications as PDF and text, plus the ETS6 SDK 6.4.0.
- `evidence/`: Test runs of the specification audit as XML and `comparison.json`.

Code: `src/knxplain/diagnostics/`. Tests: `tests/specification/` and `tests/diagnostics/`.
