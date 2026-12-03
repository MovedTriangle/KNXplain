# Download Options in the Interface, API, and Compiler

The selection for the next download is fully integrated into the existing
configuration flow. It is separate from read device values
and parameter changes. There is no automatic default and no default adoption.

Options are memoryless enum selectors from the product load procedure.
The API accepts them as explicit choices. The browser preserves already
saved options when replacing a draft.

The API uses the optional field `download_options` in the existing
preview, save, offline image, and archive endpoints. Old requests without
this field remain valid. Options are stored in the configuration draft and checked on reload.
A change of the read baseline triggers the same reassessment as before.
A pure options draft can also be saved and removed.

## Shared Target Configuration

`downloads/policy.py` replaces the check previously embedded in the load compiler.
Preview, explicit parameter activation, typed parameter preparation, and the
load plan use the same target value set. It consists of evidenced device values,
desired parameter changes, and explicitly chosen download options. The original
decoder report and the source capture remain unchanged.

The previous blanket lock for combined changes was removed.
Still rejected are unknown option IDs, invalid enum values,
memory-bound options, unproven activation, and changes to parameters
that are inactive after the chosen download option. A download decision is
never presented as a reconstructed device value or original project value.
Archives contain the explicit decision in the reproducible `load_context`.
There is no additional compiler and no knxproj runtime dependency.

## Historical example: an undocumented selector value

For `P-2936_R-977` of the time switch 1.1.22, the existing product file describes
a complete 8-bit field at address 18608 with permitted values 0/1/2.
The value read was 81h=129. The value is therefore invalid for this declaration.
The product file contains no non-empty script and no ParameterCalculation
that defines an inverse conversion for it. The second invisible reference
to the same parameter also defines no additional bit mask.

The examined ETS choose path uses `IProjectData.GetParameterValueIfActive`.
This proves the selection based on active project parameters in this path, but no
rule for recovering the project value from 81h. There is therefore no reliable
evidence to remove bit 7 or to output 81h as 1. The meaning of this byte in
the device firmware remains undetermined based on the available sources.
A universal negative proof across all ETS or firmware paths is not claimed.

This source gap does not block the preservation variant: The explicitly
chosen option `P-203_R-976=1` makes the second selector inactive according to the product rules.
The original values remain unknown. The decoder is not
bypassed.


## Historical verification

The real native interface was checked exclusively with an isolated project copy
and disabled bus access: option "remain unchanged" selected, menu language
set to English, draft saved, reloaded, and export triggered.
The browser export request contains both values separately. The creation of the
download blob was intercepted. No browser download into the user downloads
was required for this test.

The complete local M112/cEMI flow of this combined variant succeeds:
4931 transfer bytes were checked. Fresh readback shows language 1.
No modeled write access touches the ranges left out in the manufacturer recipe,
21229–21297 or 21384–21399. This is model evidence, not a physical download.

The original production files are checked for being unchanged via checksums.
The smoke detector and the four excluded device cases remain exempt.
No real device queries, write commands, or restarts for this work.
Protected tests and manifest remain unchanged. Existing virtual servers
are not changed. The additionally started isolated test server is stopped.

Completion: full run of 1613 tests passed, no errors or skips. Afterwards
55 focused tests for the final state passed. JavaScript syntax checked,
no browser errors observed. All 113 captured native production files as well as the
manifest pin and protected files unchanged. Only the existing
Starlette/httpx notice remains. The isolated test server was stopped.

Knowledge: shared options contract, combined activation, and evidenced
source limit regarding 81h documented project-locally. No global KaGe substitute graph used.
