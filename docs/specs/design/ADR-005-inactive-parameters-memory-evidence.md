# Use explained invalid memory values as evidence of inactive parameters

## Status

Accepted and implemented.

## Context

Object evidence left 84 unverified selectors on `1.1.11`. Some memory parameters read back outside their valid range. ETS shows that an active parameter receives a valid value. An invalid value can therefore constrain the selectors on paths to that parameter, provided every bit has an explanation. [Memoryless selector evidence](ADR-006-memoryless-selectors-object-evidence.md)

## Decision

Use the effective policy from `legacy_image.effective_parameter_policies`. `MinEtsVersion < 5.0` or missing `Options` implies `Background`. Otherwise, use `Options/@DownloadInvisibleParameters` (`None`, `Background` or `DefaultValue`).

Apply the rule to an invalid `Memory` value in a segment with manufacturer `<Data>`, excluding `LegacyPatchAlways="true"`, text and raw-data parameters. Every bit must be explained. Equality with background explains a bit under `Background`. An overlapping field with a valid read explains its bits under `Background` or `None`. Under `DefaultValue`, inactive overlaps can write defaults in an unproven order, so draw no conclusion. Inactivity constrains every `ParameterRefRef` placement of every reference to the parameter in the same scope. An unexplained bit, a valid read or a manufacturer default alone supplies no inactivity evidence.

Have `inactive_evidence.py` obtain evidence from the decoded rows, reading and `downloads.plan.manufacturer_background`. Collect definite and possible parameter placements in `object_activation._walk_program`. Pass the optional `inactive` set through `selector_evidence.selectors_from_objects` to `resolve_activation`, even when no object is linked. Include these placements in `_path_selectors` and have `_keeps` discard combinations that activate them. Evaluate object and parameter evidence together under `COMBINATION_LIMIT`.

## Rationale

One search can reject inconsistent combinations immediately. A separate traversal and search would duplicate work and uncover conflicts only when merging. Visibility alone is insufficient because a parameter can be hidden by `Access="None"` while active.

## Consequences

- Use image format 10, `DECODER_VERSION` 11 and an `INACTIVE_EVIDENCE` context. Keep image bytes reproducible through format 9. The change concerns decoding and performs no writes.
- Rows with evidence use status and `value_source` of `inactive` with the explanation “Inactive in the device”. A visible inactive row still blocks completeness. An inconsistency with proven active placement discards the evidence and leaves the row `invalid` with a reason. Unexplained rows retain the manufacturer-default fallback.
- Proven selectors keep `derivation: activation` and `source: selector_evidence`. The `evidence` field identifies `objects` or `inactive_parameters`.
- The last ETS version used is unknown from the reading. Older ETS versions may follow different rules. Match module placements to instance IDs through `program_contexts`.

## Verification

Cover all rule exclusions synthetically and compare fixture and project decodes before and after the change. The original `decode_all.py` and `compare.py` helpers no longer exist. The comparison of a stored reading's decode with an ETS project was removed on 2026-12-11, because KNXplain no longer compares against `.knxproj` files. Previously proven and read values must remain equal. Device `1.1.22` (`P-2936`, `ZSU_Editable`, read as `0x81`) remains unexplained. Record selector and inactive-row counts for `1.1.11`, with a runtime ceiling of twice the baseline (2.3 s on `1.1.22`).
