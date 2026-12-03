# Derive memoryless selectors from communication object evidence

## Status

Accepted and implemented. The deferred memory-evidence approach has its own [ADR](ADR-005-inactive-parameters-memory-evidence.md).

## Context

After [formula evaluation](ADR-004-parameter-formula-evaluator.md), 197 of 619 memoryless parameters remained unknown on the Busch-Jaeger device. Most depend on 28 selectors, including 130 conditional `V_Cnd` values and 20 selector values themselves. There were 151 unverified selectors affecting visibility, editability and completeness. The device had four linked objects and 40 descriptors, of which 34 were `0000`.

| Selector class | Example | Count on the subject device |
| --- | --- | --- |
| Only affects display | `Par_Help`, `Par_ErweiterteParameter_Einstellungen` | 10 |
| Affects communication objects | `Par_Output1DatapointType`, `Par_OperationMode`, constant-light switch operating mode | 8 |
| Affects memory parameters only | `Par_ActualBrightnessFilterSettings`, `Par_Leuchtmittel`, `Par_Output2DatapointType`, `Par_Dummy_Sensitivity` | 10 |

## Decision

Combine approaches A and B.

- **A. Object evidence.** After initial formula derivation, resolve activation using the existing grouped search up to `COMBINATION_LIMIT`. A linked object must be active. A definitely active object's descriptor proves its current size and flags. `0000` can represent a flagless, active one-bit object, and an uncertain object's nonzero bytes may be stale. Neither proves activation. Only a sole compatible value supported by links or proven descriptors receives `derivation: activation` and `variation: complete`. Run formula derivation again to propagate proven values into dependent conditions.
- **B. No device effect.** Assign `no_device_effect` to selectors with no storage parameters, objects or download selectors below them, including dependencies through conditional formulas. Exclude them from unverified-selector and completeness checks. Show the manufacturer default as a labeled default and never feed it into device bytes. Other product options remain visible, with read and proven values taking precedence.

If formula and activation evidence conflict, keep the value unknown and record the reason. Enable the new derivation starting with image format 9 and increment `DECODER_VERSION`. Retain byte reproducibility for earlier images.

## Rationale

The existing table path already resolves activation from links, so the reader can reuse it without introducing device-specific rules. Manufacturer defaults describe product behavior without proving the loaded state. Approach C, inference from invalid memory, was deferred until ETS behavior could be verified. That also deferred 45 `V_UI` values with invalid memory counterparts.

## Consequences

The result depends on the number of provably active objects. UI-only values remain unproven. The exact descriptor-check placement and second-pass runtime limit were delegated to implementation. The user authorized analysis of the local ETS reference for the separate approach C.

## Verification

Compare old and new decodes over fixture and project readings. Previously read or proven values must remain equal. Check linked and inactive descriptors, no-effect selectors, conflicting formula evidence and unchanged legacy image reproduction.
