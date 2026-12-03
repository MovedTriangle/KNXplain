# Update mask master data through an explicit CLI command

## Status

Accepted and implemented.

## Context

The active mask definitions govern all bus reads and programming. A `.knxprod` can include newer master data in `knx_master.xml`. In ETS it can replace the complete store for a newer version of the same schema. ETS signature verification was outside this decision.

## Decision

Update master data only through `knxplain.devices.masks.cli update`. Adopt the complete set when the schema matches the active schema, the master-data version is greater, and at least one mask has changed or is new. Require `--allow-removed` for missing masks so an incomplete master file cannot silently remove them. A newer version with identical masks is recorded as checked. An older version, an equal version or a different schema leaves the active data intact.

The shipped definitions remain the fallback. Store updates outside the source tree, in `catalog/` beside `projects/` by default, overridable with `KNXPLAIN_CATALOG`. A lock serializes updates. `master_update.consider(path)` checks the rules and commits updates atomically.

| Store entry | Contents |
| --- | --- |
| `active.json` | Active schema and master-data version |
| `<schema>/<version>/masks.json` | Complete set of mask XML elements keyed by ID |
| `<schema>/<version>/source.json` | Product file, SHA-256 and timestamp |
| `<schema>/<version>/review.json` | Review state by new or changed mask |
| `journal.jsonl` | Append-only checks, updates and reviews |

Read the active definitions through the mask registry. `MaskCatalog` and `bundled_mask_definition` use the active store and fall back to the shipped definitions when needed. The version and provenance identify the active source. `require_current_mask_files` compares against the active version.

## Rationale

Automatic updates through device adoption or `products.cli.collect` were tried and removed. An explicit command makes a store change visible and keeps installed source files immutable. Mask-by-mask replacement would obscure removals.

## Consequences

- Unchanged masks retain their capabilities. Changed masks are unavailable for reads and programming until explicitly accepted. New masks have only declared metadata until review and require a recognized `ManagementModel` to become usable.
- Removed masks remain in older store versions. A lookup can report when the mask was removed, and rollback can restore it. The device remains in the project while reads and programming are blocked.
- There is no web confirmation flow. `status` shows the active version, provenance and reviews, `check PRODUCT` previews differences without writing, `update PRODUCT` installs them, `review MV-XXXX --accept` records approval, and `rollback` reactivates the previous version. Both `check` and `update` support `--allow-removed`.

## Verification

Use synthetic master XML to cover older and equal versions, newer identical and changed data, schema mismatch, added and removed masks, concurrent updates, rollback and review gating.
