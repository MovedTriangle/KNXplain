# Correction: Consider Project Options in Image Preparation

This contract describes how explicit project application options affect
a candidate generated from a device reading.

## Effective options and image generation

`build_image(..., project_application_xml=...)` accepts the original
project application XML as a separate input. `configuration/project_policy.py`
checks the unique application/Options, family, program number, version, mask
and known option values. For this preparation, the option values override
the corresponding product values. Product XML, IDs and raw capture are not
rewritten. A default is still not guessed from missing attributes.

The existing parameter/mask preparation receives the effective options.
With a complete result, the prepared bytes are adopted into the actual
candidate segments. Their hashes and CRC diagnosis are updated.
The dependent resources are then built from these segments. Each
changed byte is recorded as `project_download_policy` in `changes`.
The previous statement `unrequested_bits_preserved` explicitly becomes false for such additional
policy changes. The origin is thus not obscured.

Incomplete masks, unresolved activation/association, segments not captured
or unsupported thin write masks lead to no partial
policy adoption. The image reports
`project_parameter_policy_preparation_unresolved` instead. Derivations from changed
policy bytes are blocked separately as unverified. This is no new
general ETS image implementation and no execution release.

The exact project XML is carried in the image Base64-encoded, together with
source hash, original and target ID, product/project options and the
adoption status. `verify_image` reads this input again and regenerates the
whole candidate. The existing archive verifier thus uses the same policy source even after
an export. Without explicit context, previous
images and their verification stay unchanged.

## Regular Preparation Path and New File

`ConfigurationDraft` and `create_app` accept the provider
`project_application_source(address) -> bytes | None`. It delivers the original
project application XML. This is not a web input with freely selectable overrides.
The source must match the full project app ID of the selected device.
Its hash is part of the draft fingerprint. A changed project context
invalidates an old preview. The offline image/archive API also carry it through.
Without a configured provider, no source file is guessed from labels or
free-text paths from the import history. The running server was not
reconfigured or started.

For the existing files, an immediately executable offline path exists:

```sh
.venv/bin/python scripts/offline/prepare_project_policy_image.py \
  tests/fixtures/specification/1.1.7.zip samples/home.knxproj \
  --output <new-archive>.zip
```

It verifies the source archive, reads only the unique unencrypted
manufacturer XML member of the project and creates a new, re-verified
archive. Existing files are not overwritten. No device/SDK run.

## Historical result for Schneider 1.1.7

The new archive carries `Background` from the source with ID suffix 2560 separately from the product
with suffix 47E1. The option is now evaluated. The complete
policy preparation stays incomplete because of 1125 unresolved activations and one
unresolved memory mapping. Therefore no guessed
Background bytes are adopted into the Schneider candidate.

`applied_to_candidate=False`, `download_ready=False`, `written=False`.
Working around these errors is no correction of the missing project option.
The existing PID27/CRC/identity/transport gates stay in place.
Manifest pin, protected tests, project/manufacturer files and original archive
stay unchanged.

Knowledge: Correction, integration and concrete limits documented project-locally.

## Historical verification

14 new independent cases. They cover real candidate bytes/adjacent bytes and
original data, incomplete masks, faulty or foreign project contexts,
recomputation despite rewritten hashes and the regular draft/API/archive path.
They also cover a stale fingerprint and the real stored Schneider reference archive.
Complete final offline run: **1353 tests passed**, no
failures/skips, 159.87s, known Starlette/httpx warning.
Source audit valid, 57 registered cases passed. Still 38 locally
verified rules, 6 blockers and 1 conflict. Conformance gate correctly exit 2.
This is no real profile acceptance. Original archive and locked files
unchanged. No device access or server restart.
