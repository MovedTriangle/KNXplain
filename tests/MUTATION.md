# Mutation testing

Start mutmut with `scripts/verification/run_mutmut.sh`, then run `mutmut results`. The modules that mutmut changes are in `source_paths` under `[tool.mutmut]` in `pyproject.toml`. The list grows by one folder per round.

Do not call `mutmut run` directly. Without `--max-children`, mutmut forks one mutant per CPU core. On 16 December 2026 such a run filled the 32 GB of the development Mac and the machine crashed. Some mutants make an endless loop that appends to a list, for example `offset = count` against `offset += count` in `downloads.resources.memory_control_requests`. mutmut stops a mutant only by CPU time, and a process that waits on swap uses no CPU time. The script and the test setup set three limits:

| Limit | Where | Value |
|---|---|---|
| Parallel mutants | `run_mutmut.sh`, variable `MUTMUT_WORKERS` | 4 |
| Memory of one mutant | `tests/conftest.py`, variable `KNXPLAIN_MUTANT_MEMORY_MB` | 1,536 MB. Above it the mutant ends with exit code 36, which mutmut counts as a timeout. |
| CPU priority and sleep | `run_mutmut.sh` | `nice -n 10`, and `caffeinate` keeps the Mac awake until mutmut ends |

The script starts mutmut through `mutmut_nested.py`. Without it, mutmut skips each decorated function, and the web routes inside `register(app, web)` get no mutants.

The main mutmut process holds the state of all mutants and needs about 2 GB of memory. With 4 mutants at the limit, a run needs at most about 8 GB.

A full run over all source paths with these limits took 71 minutes on 16 December 2026, without swap. It gave 58 timeouts. The stored exit code tells them apart: 36 is the memory guard, -24 is the CPU limit. 15 mutants filled the memory, all in `downloads/resources.py` (`memory_control_requests`, `resolve_relative_transfer`, `plan_relative_transfer`). The guard ended each of them after 1 to 9 seconds. 43 mutants only loop: the CPU limit ended them after 15 to 116 seconds, below 1.5 GB.

mutmut does not remove a moved or deleted file from `mutants/`. Delete the old copy there, or the run stops at an old test.

A parametrize id must not hold brackets, backslashes or non-ASCII characters. mutmut stores the node id and cannot select such a test again. The stats run then stops with "not found". Use `ids=safe_id` from `tests/downloads/ids.py`.

## Equivalent mutants (survivors without a defect)

| Mutant | Reason |
|---|---|
| `storage.atomic.x_durable_write__mutmut_10`, `_11` | The name of the temporary `.pending` file. No code reads this file, and `os.replace` removes it. |
| `storage.atomic.xǁJournalǁ__init____mutmut_4`, `_6` | `exist_ok=None` and the default value both act like `exist_ok=False`. |
| `storage.atomic.xǁJournalǁ__call____mutmut_9`, `_11`, `_12`, `xǁProjectTransactionǁ_save__mutmut_6`, `_8`, `_9` | Only the JSON indentation changes. Every reader uses `json.loads`. |
| `i18n.x_english__mutmut_4` | `english()` returns a value that is not a `str` without a change, so the `isinstance` guard has no effect. |
| `i18n.validation.x__length__mutmut_45`, `_61` | Pydantic sends `min_length` only for `too_short` kinds and `max_length` only for `too_long` kinds. For these inputs, the result does not change. |
| `i18n.validation.x_message__mutmut_3`, `_5`, `_8` | The default for a missing `type`. `""`, `None` and `"XXXX"` all give the general fallback text. |
| `i18n.validation.x__field__mutmut_5`, `_7` | The default for a missing `loc`. `ValidationError.errors()` always contains `loc`, and `error_text` is the only caller. |
| `settings.x__section__mutmut_7`, `_9` | `encoding=None` uses the locale encoding, which is UTF-8 on the development hosts. `"UTF-8"` and `"utf-8"` are the same codec. |
| `settings.x_ui_settings__mutmut_2` | If `environ` stays `None`, `config_path(None)` reads `os.environ` itself. The result is the same. |

## Round 2: `transport/`

Result: 3,440 killed, 14 timeouts (detected), 676 survived, 123 without tests. The survivors fall into the categories below. A new survivor that fits none of them is a gap in the tests.

| Category | Count (about) | Reason |
|---|---|---|
| Text of technical errors | 500 | The tests check the type of the error (`APDUError`, `ValueError`) and that nothing was sent. They do not pin the English wording of `check(...)` messages or `integer(...)` labels. User texts from `t()` are different: tests check that they have a German translation. |
| `basic_restart_contract` | 41 | A fixed report dictionary. The tests check only the fields that a caller decides on. |
| Default byte order | 25 | `int.to_bytes(2)` and `int.from_bytes(raw)` use `'big'` as the default since Python 3.11. |
| Duplicate guards | 40 | `property_read_requests`, `property_write_requests`, `encode_request` and `cemi.address` check a bound. Then `encode_request` or the 16-bit check refuses the same value again with an `APDUError`. Examples: `apdu.x_property_read_requests__mutmut_16`, `_67`, `apdu.x_encode_request__mutmut_132`, `cemi.x_address__mutmut_26`. |
| `limit` passed through | 4 | `decode_request`, `decode_response` and the plans check the length with the same limit before the inner call. Examples: `apdu.x_decode_request__mutmut_199`, `apdu.x_property_read_requests__mutmut_144`. |
| Values that no caller reads | 15 | One example is `r['service']` after a memory write (`apdu.x_encode_response__mutmut_30` to `_32`). Another is the expected key in `send`, because the explicit `key` wins (`send__mutmut_21`, `_31`). A third is the result of an ACK future (`receive_datagram__mutmut_124`). |
| Same result on another path | 20 | A header that is one byte too short fails one line later with another `APDUError`. Examples: `receive_datagram__mutmut_4`, `_5`, `_39`, `_40`, `_management_frame__mutmut_1`, `_2`. A missing count in `counts.get(..., 0)` cannot happen. The reason: `project_groups_seen` is always a part of `group_addresses` (`group_observation.x_compare_observations__mutmut_44` to `_81`). `break` and `return` in `_collect` both run the `finally` block. |
| Defaults of other libraries | 10 | `object_instance=1` and `start_index=1` are the defaults of `CEMIMPropInfo`. `auto_reconnect=True` is the default of `ConnectionConfig`. Every xknx transcoder has a `unit` attribute. A local socket without `local_addr` binds on the first `sendto`. |
| Timeout and other constants | 10 | The defaults `timeout=3`, `heartbeat_interval=30` and the 5 s limits of `write_switch` and `read_group`. A test can only copy the number. |

The 123 mutants without tests are in code that needs a real gateway or only passes a call on. This covers `knxnetip_description.request_description`, `frame_log.enable_frame_log`, the adapter factories and `wait_for_new_epoch` of `BusMonitor`, and `test_send._tcp_opens`. These paths get their tests in the folder of the code that they call (`commissioning`, `programming`).

## Round 3: `commissioning/`

Result after the review: 4,743 killed, 518 survived (4 of them suspicious), 938 without tests.

The review went in two steps. An automatic sort put 427 survivors into the categories below. The remaining 191 were read one by one. About 25 of them showed real gaps, and new tests now kill them. One example is the guard before `write_step` of the own gateway. Others are the recovery of a rollback job and of a foreign coupler. The origin check with contradicting router properties is a fourth. The others fall into the categories of the table. A single rerun of `service._settle__mutmut_6` killed it, so a full run can report a few mutants as survivors by mistake.

The tests check every refusal through `refused()` in `tests/commissioning/conftest.py`. This helper makes sure that the error text has a German catalogue entry. Thus a refusal that loses its text, or that has no translation, fails the test.

| Category | Reason |
|---|---|
| Text and placeholder values of messages | Tests check that a refusal is translated, not its wording or each value in it. Examples: `coupler.x__check_target__mutmut_13` and `coupler.x_rollback_plan__mutmut_78`. |
| `copy.deepcopy` against `copy.copy` | No caller changes the nested values after the transformation. Examples: `project_update.x_readdress_project__mutmut_98` and `_105`. |
| Defaults of `dict.get` | The reading or the report always contains the key, because the adapter and the job write it. Examples: `serial.x__check_identity__mutmut_10` and `coupler.x_check_coupler_identity__mutmut_3`. |
| Report fields that no caller reads | Initial values that the job overwrites before the first save (`'status': 'prepared'`), and the keys of the simulation preview. |
| Same refusal on another path | A condition in a chain fails, and the next check refuses the same input with another translated text. Examples: `project_update.x_readdress_project__mutmut_55` and `coupler.x_coupler_plan__mutmut_34`. |
| Application identifiers | `split('_A-', 1)`, `rsplit` and `split(..., 2)` give the same parts for every real application ID. The same applies to `manufacturer[2:]` against `[3:]`, because the manufacturer number has a leading zero. |
| Constants | Timeouts (120 s, 600 s), the preview lifetime (300 s) and the limit of 64 open previews. |
| JSON indentation and file names that differ only in case | Readers use `json.loads`. The development disk is not case-sensitive (APFS), so `'REPORT.JSON'` finds `report.json`. |
| Parameters that the test models ignore | Project groups for the bus adapter, the `timeout` of a broadcast round, `_flatten` of the link draft. The real adapters use them. A test with a real bus is part of the `devices/` round. |
| Simulation models | Fields of `adapter/virtual.py` that no check reads (for example `programming_mode`, `transport`, `sources_on_line`). |
| Digest details | `sort_keys` in `reviews.digest` and `_state_digest`: each digest is built from dictionaries with a fixed key order. |

After round 11, tests with a fake bus cover this code, except `cli.py` (see "Start of the application and real bus adapter"). In round 3, the 938 mutants without tests were in code that needs a real bus: `cli.py`, `adapter/xknx.py`, and the reading functions `query_factory_address`, `_read_unicast` and `read_new_device_identity` of `new_devices.py`. They use the device reader of `devices/` and get their tests in that round.

### Fixed findings

| Place | Finding | Fix |
|---|---|---|
| `AddressPlan`, `CouplerAddressPlan`, `NewDevicePlan` | An invalid gateway IP address raised the English error of `ipaddress`. | `serial.gateway_address` refuses with "Das Gateway braucht eine IPv4-Adresse." It also refuses integers, which `ipaddress` accepts. |
| `AddressCommissioning._guarded_adapter` | A write that the guard refused kept the job open as `delivery_unknown`, although nothing was sent. | The guard raises `WriteNotSent`. `send_once` and `GatewaySelfJob._write` then set `write_attempted` back to `False`, so the job ends as `rejected` and a new preview is possible at once. If an earlier gateway step was already sent, the job stays `delivery_unknown`. Tests: `tests/commissioning/test_write_guard.py`. |

## Round 4: `products/`

Result: 4,189 killed, 738 survived (2 of them suspicious), 165 without tests. The tests build a small product database in the KNX schema (`tests/products/conftest.py`): an application with parameters, objects, conditions and a module, plus hardware and master data.

The first run left 1,044 survivors. Their review followed the method of round 3. Each of the 558 survivors outside the categories was read. New tests now cover the real gaps, for example float values and text patterns, parameters with `Property` memory, and modules inside a `choose` branch. Module objects with their own text parameter, and the manifest checks of a legacy conversion, are covered too.

| Category | Reason |
|---|---|
| Message text and placeholder values | About 460. Tests check the type of the error, and for user texts the German catalogue entry. |
| JSON formatting | `indent` and `ensure_ascii` of the provenance and manifest files. Readers use `json.loads`. |
| Constants of a window or a limit | The passage window of 420 characters, the 32 MiB and 64 MiB limits, and the cache of 8 master data files. |
| Equivalent string helpers | `split('}', 1)` against `rsplit` or `split` for tags with one namespace. The same applies to `upper()` against `lower()` on both sides of a comparison. `iterparse` with `start` or `end` events finds the same first header element. |
| Names of temporary files and folders | `products.knxprod`, `conversion-`, `.tmp` and `staging`: no reader uses them. |
| Ranges of other formats | The 64-character limit of a parameter value has an effect only for text fields of more than 64 bytes. The test products have none. |

The 165 mutants without tests are in `cli/collect.py` and `cli/register_conversion.py` (argument parsing and output), and in `collection.sha256`.

### Fixed bug

| Place | Finding | Fix |
|---|---|---|
| `help_texts.info_texts` | The function took the first `Dynamic` element anywhere in the program. In the KNX schema, `ModuleDefs` come before the main `Dynamic` element, so applications with modules lost the info texts of their main parameters. | The function takes the direct child `Dynamic` of the program, as `describe_parameters` does. Test: `TestHelpTexts` in `tests/products/test_product_lookup.py`. |

### Observation without a fix

`parameters.validate_parameters` compares the length of a text in characters with `max_bytes`. The function does not know the text encoding. The memory image later checks the encoded length again ("Encoded text exceeds declared field"), so no text too long reaches a device. But a text with umlauts can pass the first check and fail only at the image.

### Removed dead code

| Place | Reason |
|---|---|
| `publishing.recover_local_files` | `record = json.loads(manifest.read_text())` was never used. `ProjectTransaction.commit()` reads the manifest itself. |
| `coupler._check_target` | The condition `not ...endswith('.0')` never changed the result. Another device at `area.line.0` already blocks the target as taken. |

## Round 5a: `configuration/` tables and bytes

The folder is split in two rounds. Round 5a covers the modules that turn tables and memory into bytes. These are `crc`, `mcb`, `layout`, `errors`, `text_encoding`, `object_size` and `group_objects`. They also include `communication_tables`, `communication_capture`, `table_formats/`, `captured_regions`, `fixups` and `image_diagnostics`. Round 5b covers the parameter logic, the decoder, the reader, the image and the service (`tables.py`, `reading_reconcile.py` and all others).

Result after the review: 3,613 killed, 251 survived, 23 without tests. The tests build small application programs from XML in memory (`tests/configuration/conftest.py`). The mask version selects a bundled mask definition and so the table formatter.

The first run left 385 survivors. Each one was read. About 60 showed real gaps, and new tests now kill them. Examples are the boundaries of a product range (start 0, end 65536) and a link through address index 0. Others are an association index beyond the address table and the flags of the empty object 0 of the property formats. The acknowledge field of exactly 8 addresses is a fifth example. A targeted rerun killed `system300.xǁSystem300ǁparse__mutmut_66`, which the full run had reported as a survivor.

| Category | Reason |
|---|---|
| Message text and placeholder values | About 110. Tests check that a refusal is translated, not its wording or each value in it. This includes the `bound` texts of `dynamic_extents` and the English `check(...)` texts of `fixups`, which are technical errors (`APDUError`). |
| `crc.convention_evidence` | 58. A fixed evidence record for the release gate: the keys, the constant fields and the input vectors. Tests check the values that a caller decides on: matching AUG forms, the check values and that no execution CRC is selected. |
| Technical type errors | 20. The `TypeError` texts of `crc` and `mcb` (`# i18n-ok: technical`). |
| Default byte order | About 10. `int.to_bytes(2)` and `int.from_bytes(raw)` use `'big'` as the default. |
| `image_diagnostics` report texts | About 15. The `proof` and `scope` texts, `copy.copy` against `copy.deepcopy` (no caller changes the nested values) and `proof = ""` against `None` (both are false). |
| Equivalent logic | `sending_block` ignores the third field of its input, so `True` against `False` in `System7.parse`, `System300Legacy.parse` and `PropertyFormat._association` has no effect. `j / 8 < len(bits)` equals `j // 8 < len(bits)`. `split(b"\0", 2)[0]` gives the same first part. `"ASCII"` is the same codec as `"ascii"`. `'FF'` and `'ff'` are the same hex. |
| Duplicate guards | `encode_descriptor`: `set(flags) != set(FLAGS)` already refuses unknown flags (`unknown = None`). `apply_flag_changes`: an unknown flag or a value that is not a truth value fails in `encode_descriptor` with another translated text. `sending_block`: `(number, index) <= previous` with an equal pair needs a repeated object, which the first condition catches. |
| Same result on another path | `_check_dynamic_capacity`: both sizes are even, so `available + 1` never changes the result. `dynamic_extents`: an association table at the segment end fails the next bound. `object_entries` and `parse_reserved_slots` with `count = 1` for empty data: `object_entries` refuses the same capture. `max(refs, default=-2)` gives `range(-1)`, which is empty like `range(0)`. `_fill_free_slots`: `break` against `continue`, because a slot without a match leaves no match for the later slots. `fixups`: the default of `Address` in the hex branch is never used, because that branch needs an `Address` that starts with `0x`. |
| Slice width of an old entry | `object_table` passes two entries of old bytes. Every writer reads only the bytes of its own entry. |
| `fixed_flags` default bit | `_FIXED_BITS.get(name, 1)`: bit 0 is the priority, no flag. |
| Layout name of a memory image | `serialize_memory_tables`: the System 7 schema does not read `TableImage.layout`. |

The 23 mutants without tests were in `project_tables.py`. No module called `project_tables()`, so the module is removed (see the table of removed dead code).

### Fixed findings

| Place | Finding | Fix |
|---|---|---|
| `table_formats.base.serialize_memory_tables`, `communication_capture._capture_extents` | `raise X(str(error))` turned the translated text into a plain `str`. The text lost its source. Thus `english()` did not rebuild it, and `refused()` failed. | Both pass `error.args[0]` on. Tests: `TestMemoryTables` in `tests/configuration/test_table_formats.py` and `TestCaptureTableSegments` in `tests/configuration/test_communication_capture.py`. |
| `table_formats.base.preset_byte` | An empty or short `Data` element of a product segment raised `IndexError`. Invalid Base64 raised an English `binascii.Error`. | `_segment_bytes` refuses both with a translated text. It does not return `None`. With `None`, knxplain writes its own count byte for a broken product. The same check applies to `Mask`. Tests: `TestPresetByte` in `tests/configuration/test_table_formats.py`. |

### Removed dead code

| Place | Reason |
|---|---|
| `configuration/project_tables.py` | No module in `src/` called `project_tables()`. For a memory format it always failed, because an empty base has no own address. |

### Open findings

| Place | Finding |
|---|---|
| `devices/acquisition.py` | The same `raise X(str(error))` pattern. It gets its fix in its own round. The places in `decoding.py`, `reader.py`, `service.py` and `tables.py` are fixed in round 5c. |

## Round 5b: `configuration/` parameter logic

Round 5b covers the formula engine and the parameter logic. The modules are `script_engine`, `formula_worker`, `formula_dependencies`, `calculation_rules`, `calculations` and `derivation`. They also include `parameter_context`, `object_activation`, `activation_resolution`, `selector_evidence`, `inactive_evidence`, `object_resolution`, `state_evidence`, `project_policy`, `legacy_image` and `first_values`.

Result: 7,301 killed, 8 timeouts (detected), 183 survived, none without tests. The formula tests run the real V8 worker (`py_mini_racer`) in a local subprocess. Only its failure paths are faked. The activation tests build their products with `tests/configuration/activation_xml.py`.

Each survivor was read. The first full run left about 2,000 survivors. New tests closed the real gaps. Examples are union inheritance, every bit layout boundary and module scopes. Others are the combination limit of the activation search and all policy decisions of the legacy parameter image.

`formula_dependencies._analyse` keeps its results in an `lru_cache`. mutmut forks every mutant from a parent process that has a filled cache, so the mutated parser never ran and 206 mutants seemed to survive. An autouse fixture in `tests/configuration/test_formula_dependencies.py` now clears the cache before each test.

| Category | Count (about) | Reason |
|---|---|---|
| Message and report texts | 45 | Technical `require(...)` texts of `calculations`, the `reason` and `effect` texts and the `authority` text of the legacy image. Tests check the type of the error or that a text is set. User texts from `t()` have a German catalogue entry. |
| Defaults of required XML attributes | 30 | `RefId`, `ParamRefId`, `TargetParamRefRef` and the `Id` of a program. The KNX schema requires them. Some defaults are only compared with a fixed value (`DefaultUnionParameter`, `Access`), so `None`, `''` and `'XXfalseXX'` give the same result. |
| Defaults of `dict.get` that no input reaches | 15 | A filter before the call makes sure that the key exists, for example `script_notes` reads `Language` only for nodes that have it. |
| Equivalent logic | 35 | `index / 8 < len` equals `index // 8 < len`. `range(width*9)` adds loop passes above the field mask. The priority numbers of `_PolicyImage.stage` only order the actions, and a plain default never meets a background. The mask of a field is computed twice with the same formula. A TypeColor field always has bit offset 0, so the shift direction has no effect. Eight parser variants of `formula_dependencies` showed no difference in a fuzz run over 136,351 programs. |
| Guards that another check repeats | 25 | One example is the second range guard of `derivation._domain`. Others are the bit checks of `contexts` that an earlier clause refuses, and `layout_error` against a missing `target`. |
| Optimisations | 15 | `relevant_nodes` restricts the activation walk, and the text analysis of a formula limits which unknown inputs vary. A mutant that walks or varies more gives the same values. |
| Unreachable guards | 5 | The options of an unknown `choose` are never empty, and a `Module` element always has its scope. `_broken` in `activation_resolution` looks unreachable, because every valid combination already keeps all linked objects active. A random search over about 57,000 programs found no case (hypothesis, not proof). |
| Default byte order and `errors='strict'` | 15 | `'big'` and `'strict'` are the defaults of Python. |
| Values that no caller reads | 5 | For example the sets in `_PolicyImage.uncertain`, of which only the keys are read. |
| Buffer size and style of the worker | 5 | The parent writes one line, flushes and reads one line. `MANAGEMENT_STYLE` of System 2 is never used, because every System 2 mask reports the load state by property. |

### Fixed findings

| Place | Finding | Fix |
|---|---|---|
| `script_engine._program` | An unhashable input value (list, dict, set) raised `TypeError` before the value check. | The value check runs first and refuses with `CalculationError`. Test: `TestInputValidation` in `tests/configuration/test_script_engine.py`. |
| `legacy_image._encoded` | A float value that is no number raised `decimal.InvalidOperation`, which the image build did not catch. The build stopped. | The value is refused with "Der Wert eines Gleitkommaparameters ist keine Zahl." A report value is preserved, an image parameter blocks. Tests: `TestEncodedFloat` and `TestUnusableValues`. |
| `formula_dependencies` | The docstring named `var`, `let` and `const`, but only `var` was read. | `let` and `const` are read like `var`. This can only overestimate the dependencies, which is the cautious side. Test: `TestAssignments`. |
| `object_activation._walk_program`, `activation_resolution._path_selectors` | `Choose` in upper case counted as a choose, unlike `parameter_context.activation`. The KNX schema has only `choose`. | Only `choose` counts. Tests: `test_capital_choose_is_no_choose_as_in_the_knx_schema` and `test_a_capital_choose_is_no_choose_and_proves_no_selector`. `downloads/policy.py` and `downloads/modules.py` follow in the `downloads/` round. |
| `object_activation._walk_program`, `activation_resolution._path_selectors` | An `Assign` in a nested block held only inside the block. `parameter_context.activation` keeps it for everything after it. A product with such an `Assign` got different activations for the parameter image and for the communication tables. | All walks follow `parameter_context`: an `Assign` holds after its block, and each `choose` branch and module instance works on its own copy. The real MDT motion detector assigns values at page level. A value that holds only in its block has no effect there. A scan of 29 applications in 12 real product files shows no difference between the walks. Tests: `TestAssign` and `TestAssignInTheSearch`. |

### Removed dead code

| Place | Reason |
|---|---|
| `legacy_image._PolicyImage.encoded` | The branch for a Background policy without a background. `rule_for` already returns for every such field. |

### Decisions and observations

| Place | Decision or observation |
|---|---|
| `calculations._evaluate` | A non-finite old result and a non-finite new result count as unchanged, so the type check does not run and the device value stays. Decision of the user: keep it. |
| `formula_dependencies` | The parser reads a small subset of JavaScript with regular expressions. It accepts some invalid text, such as `a = ;`. Such a formula fails in V8, and no wrong value results. Open todo R9: replace the parser by acorn in the V8 sandbox. |
| `state_evidence._read_family_state` | Phase `after` without a recorded phase `before` raises `KeyError`. The reader always records `before` first. |
| `activation_resolution` | A fixed selector (TypeNone) appears in `defaulted`, although it is a constant and no manufacturer default. No result is wrong. |

## Round 5c: `configuration/` decoder, reader, image and service

Round 5c covers the rest of `configuration/`: `decoding`, `tables`, `reading_reconcile`, `reader`, `service`, `image`, `project_image` and `archive`. The CLI modules `configuration/cli/build_image.py` and `configuration/cli/decode.py` hold only argparse and printing. They get no tests.

| Module | Killed | Survived | Timeouts (detected) | Source of the numbers |
|---|---|---|---|---|
| `decoding` | 2,472 | 121 | 0 | private run |
| `tables` | 1,990 | 10 | 0 | private run |
| `reading_reconcile` | 60 | 0 | 0 | private run |
| `reader` | 2,216 | 55 | 1 | mutmut, 15 December 2026 |
| `service` | 1,961 | 54 | 2 | mutmut, 15 December 2026 |
| `image` | 4,314 | 253 | 1 | mutmut, 15 December 2026 |
| `project_image` | 756 | 9 | 0 | mutmut, 15 December 2026 |
| `archive` | 358 | 3 | 0 | private run |

The four timeouts are endless loops: `reader._memory#28`, `service._valid_subset#5` and `#7` (`while rejected or progress`, `progress = True`), and `image._calculation_effects#322` (the reversed stop condition).

The helper report for `image` gave 25 survivors. A run of every survivor against the tests gave 324. The difference was a fault of the helper run, not of mutmut. The review of all 324 added 41 tests and killed 83 mutants. For `project_image`, the translated check texts at first hid three bound mutants, because the bound and the later check both gave a translated text. The tests at the bounds now name the check that answered.

| Category | Count (about) | Reason |
|---|---|---|
| Message texts and placeholders | 140 | Technical `_check(...)` texts of `image`, the `None` message and the placeholder values of translated texts. Tests check that a refusal is translated, not its wording. |
| Default byte order, `zip(strict=True)` and wide loops | 20 | `'big'` is the default. Both sides of `zip` come from the same hex. `range(9)` and `range(width * 9)` add bits outside every mask. |
| Copies of data that nobody changes | 10 | `copy.copy` against `copy.deepcopy` where the nested values are strings or are replaced as a whole. `apply_fixups` already copies the segments. |
| Guards that another check repeats | 25 | `_require_active` never refuses first: `validate_parameters` in `_with_derived` refuses the same input. Other examples are the second range check of a calculated value and the length bound of `load_selector_values` after `_selector_policy`. The overlap check of `build_image` repeats `inventory`. The address and product hash of `inventory` repeat the decoder. In `project_image`, a segment of 65,537 bytes also breaks the total bound with the same text. |
| Defaults and branches that no input reaches | 30 | Every key of `descriptions` and `fields` exists. Every test product has `Code` and `Parameters`. `_tables` always gets an `app`. `RawTables` does not read the table locations. `bind_dependencies` computes `resource_binding_complete` again from the blockers. |
| Not covered: missing test data | 30 | The success path of link additions (`_apply_tables`, `_record_extras`, `verify_image`). Warnings of a table rebuild. Relative segments in the edit buffers. Supplemental segments in a built image. An MCB with two segments. Both tables in one block. Captured identities of the resource binding. A derived value whose visibility depends on the edits. Their refusal paths have tests. |

`reader`, `service`, `decoding`, `tables` and `archive`: the survivors are classified in the reports of the helpers. The main groups are message texts, default arguments of `xknx` calls, default byte order, copies of read-only data and guards that another check repeats.

### Fixed findings

| Place | Finding | Fix |
|---|---|---|
| `decoding`, `tables`, `reader`, `service` | `raise X(str(error))` lost the source of a translated text. | `raise X(*error.args) from error`. Tests use `refused(X)`. |
| `reader.read_configuration` and the security mode query | A failed reading stored `"<Class>: <text>"`, in English also in German. | Decision of the user: only the text. A translated text passes on unchanged. Any other error shows "The device could not be read." and keeps `"<Class>: <text>"` in `error_details["technical"]`. Tests: `TestFailedCapture` in `tests/configuration/test_reader.py`. |
| `service.describe`, `service.plans`, `reader` rows | `str(error)` turned translated reasons into plain text. | New helper `knxplain.i18n.message(error)` keeps the source. Tests: `TestMessage` in `tests/i18n/test_translation.py`. |
| `image._check`, `project_image.check` | 17 English check texts can reach the user. | Decision of the user: they are translated. `project_image` raises `ValueError` instead of `APDUError`. 9 internal checks stay English. |
| `decoding` | A wrong segment shape, an invalid hex region and a time without time zone gave untranslated errors. | Refused with the existing translated texts. |
| `tables` | A missing `layout` and a group address that is no `str` gave `KeyError` and `AttributeError`. | Refused with translated texts. |
| `legacy_image._encoded` | A text that cannot be encoded even after NFKC gave an English codec error. | "The text cannot be stored in the text encoding of the device." |
| `reader.save_reading` | An address that xknx cannot parse raised `CouldNotParseAddress`. | Refused as "Invalid device address." |
| `archive` | Bytes that are no ZIP file raised `BadZipFile`. | "The archive is not a ZIP file." |

### Decisions and observations

| Place | Decision or observation |
|---|---|
| `tables._write` | Address and association table under `DynamicTableManagement` in one code segment: any growth of the address table is refused. Decision of the user: keep it until a real device with this layout can be checked (todo R10). |
| `service.offline_image` | Reads `self._entries` for `readdress_pending` without `self._lock`. Only a dictionary read, no corruption. |
| `archive` | Fixed before round 6b: a `product.knxprod` member that is no ZIP file is refused with "The product file in the archive is not a ZIP file." Tests: `test_a_product_file_that_is_no_zip_file_is_refused` in both archive classes. |
| `tables._link_pairs` | Fixed before round 6b: `devices.table_image.parse_group_address` refuses a group address of another form (`'1/2'`, `'a/b/c'`) with the translated "Invalid group address". Test: `test_a_group_address_of_another_form_is_refused_with_a_translated_text`. |

## Round 6a: `downloads/` planning

The folder is split in two rounds. Round 6a covers the 18 planning modules in the table below. Round 6b covers the execution: `engine`, `runtime`, `preflight`, the `partial` modules and the rest.

Result (mutmut, 16 December 2026): 11,854 killed, 291 survived, 31 timeouts (detected), none without tests. The tests are in `tests/downloads/`: 2,739 tests. Three helper runs measured the modules first. mutmut gave the same counts, with at most one mutant of difference per module.

| Group | Killed | Survived | Timeouts |
|---|---|---|---|
| `plan`, `load_rules`, `markers`, `modules`, `policy` | 3,920 | 53 | 0 |
| `evidence`, `mask_features`, `tasks`, `runtime_image`, `system_b`, `contracts`, `typed_contract`, `execution_profile`, `candidate` | 3,977 | 115 | 0 |
| `resources`, `absolute`, `property_transfers`, `targets` | 3,957 | 123 | 31 |

The 31 timeouts are endless loops: a loop counter that does not advance, a `<=` loop bound, or a 64 KiB chunk bound moved by one. Some of them also fill the memory (see the limits at the top of this file).

| Category | Count (about) | Reason |
|---|---|---|
| Text of technical errors and placeholders | 175 | English `check(...)`, `integer(...)` and `_require(...)` texts, and the placeholder values of translated texts. Tests check the error type or the catalogue entry. |
| Defaults of `dict.get` and arguments that change nothing | 30 | `Access`, `Name`, `StartAddress` and `Length` defaults act like `''`. `states.get(marker, {})` meets only filled markers. `selector_fields(app, None)` recomputes the same contexts. |
| Same result on another path | 30 | Ties of a sort, `None` against `False`, `break` at the last table, loop bounds over an empty range. In `resources._PlanBinding.relative_transfer`, `break` against `continue` gives the same result, because the write must cover every segment of the object (`len(chosen) != len(spans)`). |
| Guards that another check repeats | 20 | `Emitter.control` bounds `ObjIdx`, `PropId`, `StartElement` and `Count` before they are read again. `count <= 4095` makes `+ 2 <= MAX_IMAGE_BYTES` always true. `base == 0x100000` also fails the size check. |
| Default byte order, hex case | 25 | `'big'` is the default. `'FF'` against `'ff'`. |
| `<` against `<=` between indexes of two audit rows | 8 | Two rows never share an index. |
| Application identifiers | 4 | `split('_', 1)` and `split('_', 2)` give the same first part for real ids. |

### Fixed findings

The helpers first wrote these as `xfail(strict=True)` tests. Decision of the user: fix them before round 6b.

| Place | Finding | Fix |
|---|---|---|
| `tasks.bind_task_events` | A product project image has `'source_snapshot': None`. `image.get('source_snapshot', {}).get(...)` then raised `AttributeError` instead of the blocker `task_resource_context_unresolved`. | `(image.get('source_snapshot') or {})`. Test: `test_tasks.py::TestProductProjectImage::test_a_task_of_an_unknown_lsm_is_a_blocker_when_the_mask_has_no_application_control`. |
| `resources.build_resources` | The same pattern twice. No caller passes a project image today. | The same fix. Test: `test_resources.py::TestProgramIdentity::test_a_product_project_image_without_a_reading_adds_no_identity`. Since the fix, `tables._apply_property__mutmut_36` (`snapshot` against `None`) survives as an equivalent mutant: `_baseline_segments` reads only `relative_segments`, and the reading changes only the program identity. |
| `execution_profile.execution_model` | An application without a valid `MaskVersion` has `mask_version = None`. The refusal text formatted it with `:04X` and raised `TypeError` instead of a translated `ValueError`. | Refused first with "Invalid mask version of the application." Test: `test_execution_profile.py::TestExecutionModel::test_an_application_without_a_valid_mask_version_is_refused_with_a_translated_error`. |

### Removed dead code

| Place | Reason |
|---|---|
| `plan._compile_source_plan(..., _source_only=True)` | No code in `src/` passed the flag. Its branches in `_Emitter.choose`, `_unused_merges` and `_bind_operation`, and the blocker codes `load_selector_without_matching_branch`, `module_load_procedures_not_compiled` and `implicit_segment_transfer_not_compiled` came only from it. `compile_load_plan` now holds the pipeline itself. `absolute.bind_absolute_transfers` no longer filters the removed code. |

### Observations

| Place | Observation |
|---|---|
| `absolute.bind_absolute_transfers` | A `control_state` with only `EnableSegmentWrite` raises `KeyError`. `load_rules.normalize_controls` always writes the full state. |
| `resources._property_tables` | A System B mask with `GroupAddressTable` in the property space raises `AttributeError`, because `SystemB` has no `element_counts`. No bundled mask has this layout. |
| `tasks.bind_task_events` | An odd `online_task_identity_hex` raises an untranslated `ValueError` from `bytes.fromhex`. |

## Round 6b: `downloads/` execution

Round 6b covers the 14 execution modules in the table below. `adapter/protocol.py` holds only a protocol class with two signatures and gets no tests.

Result (mutmut, 21 December 2026): 10,984 killed, 820 survived, 7 timeouts (detected), none without tests. The tests are in `tests/downloads/`: 3,155 tests in 14 files. The engine, the bus and the management connection are fakes in memory. Four helper runs measured the modules first. mutmut gave the same counts, apart from the modules with removed dead code.

| Group | Killed | Survived | Timeouts |
|---|---|---|---|
| `engine` | 4,029 | 347 | 0 |
| `runtime`, `sessions`, `error_policy`, `adapter/read_only` | 1,599 | 224 | 1 |
| `preflight`, `path`, `selection` | 2,315 | 109 | 6 |
| `partial`, `partial_baseline`, `partial_context`, `partial_runtime`, `differential`, `first_programming` | 3,041 | 140 | 0 |

The CPU limit ended all 7 timeouts after about 20 seconds. `preflight.inspect_archive__mutmut_35` (`asyncio.timeout(None)`) is a real endless wait. The others also ended as killed in single reruns of the helpers, so the load of the machine decides.

In the helper run of `engine`, 48 mutants ended at the memory guard: a failing test there builds a failure report of about 1.7 GB. In mutmut these mutants end as killed.

| Category | Count (about) | Reason |
|---|---|---|
| Text of technical errors, labels and report notes | 715 | English `require`, `check` and `integer(..., label)` texts, the `note` and `limitations` texts, and the placeholder values of translated texts. Tests check the error type or the catalogue entry. |
| Default byte order, hex case | 40 | `'big'` is the default. `'FF'` against `'ff'`. |
| Values that no caller reads | 35 | Unused arguments and the dummy arguments of a width probe in `runtime._resource_property`. The xknx defaults `property_index=0`, `start_index=1` and those of `CEMIMPropInfo`. Initial statuses that every path overwrites. The phase value `'loading'`. |
| Guards that another check repeats | 15 | `max_count == 0` fails the next count check. `0 < len(raw) <= 65536` and `min(desc.max_count, 256)` in `engine`. |
| Equivalent logic | 15 | `// 2` against `/ 2` for an even-length hex text, shallow copies of flat data, `None` against `False`. |

### Fixed findings

The helpers first wrote the bug as an `xfail(strict=True)` test. Decision of the user: fix bugs and dead code before the next round.

| Place | Finding | Fix |
|---|---|---|
| `partial_runtime.require_outside_writes_covered`, `preflight.DownloadPreflight.check_rights` | `op.get('prepared_data_hex', op['inline_data_hex'])` evaluated the default at once. A write with only prepared data raised `KeyError`. | `op.get('prepared_data_hex', op.get('inline_data_hex'))`, as in `runtime_image` and `property_transfers`. Tests: `test_a_prepared_program_id_alone_is_enough`, `test_prepared_bytes_alone_are_enough`. |
| `tests/downloads/test_preflight.py` | A parametrize case held an `OnNth` hook, which counts its requests. mutmut runs each test twice in one process, so the second run had a used hook, and the clean run of mutmut failed. | Factories that build a new hook. A probe that runs the whole suite twice in one process passes. |
| `tests/downloads/ids.py` | A `memoryview` id held its memory address, so pytest-xdist workers collected different ids. | `safe_id` uses the type name for a repr with an address. |

### Removed dead code

| Place | Reason |
|---|---|
| `runtime.probe_pid56` | The check of object index 0 and PID 56 repeated the `raw[:2] == b'\x00\x38'` check of the same bytes. |
| `runtime._resource_property` | `expected is not None` was always true. |
| `sessions.validate_sections` | The counter `sections`: a restart needs an open connection, so it always follows a connect. |
| `path.coupler_candidates` | `dict.fromkeys`: the candidates never repeat. A helper checked all 65,536 address pairs. |
| `engine._check_sessions` | `connected_operations and`: `validate_sections` refuses a plan without `LdCtrlRestart`, which is not local. |

### Kept on purpose

| Place | Reason |
|---|---|
| `runtime._resource_property`, table entry `7: (4, 9)` | Without it PID 7 takes the generic path, which also refuses a written PID 7 on a resource that is not writable. That is a change of behaviour, not dead code. |
| `path.gateway_lines_clear`, `ValueError` in the `except` | A guard against changes in xknx. |
| `downloads/first_programming.py` | Phase 2 of the first programming (`docs/ai/plans/2026-12-13-first-programming-phase-2.md`, paused). Phase 3 connects it. |
| `differential.load_state` | The read counterpart of `save_state`, which `programming/job.py` uses. |
| `partial_baseline.collect_partial_baseline` | Used by `scripts/diagnostics/read_partial_baseline.py`. |

### Observations

| Place | Observation |
|---|---|
| `partial.PartialExecution.candidate` | If the reading lacks the parameter segment, a sparse candidate raises an untranslated `StopIteration`. A test pins it. |

## Round 7a: `devices/` and `devices/masks/`, top level

The folder `devices/` is split in three rounds. Round 7a covers the modules directly in `devices/` and directly in `devices/masks/`. Round 7b covers the masks `system1`, `system2` and `system7`. Round 7c covers the other masks. `devices/cli/` and `devices/masks/cli.py` hold only argparse and printing and get no tests. `masks/errors.py` and `masks/inventory.py` have no mutants.

Result (mutmut, 21 December 2026): 9,020 killed, 154 survived, 3 timeouts (detected), none without tests. The tests are in `tests/devices/`: 2,789 tests in 32 files. The bus, the management connection and the mask store are fakes. A synthetic `knx_master.xml` in a temporary folder replaces the real `catalog/` store. Four helper runs measured the modules first. mutmut gave the same counts, apart from the modules with fixes or removed dead code. mutmut first marked 6 mutants as suspicious. A single rerun killed all 6.

| Group | Killed | Survived | Timeouts |
|---|---|---|---|
| `discovery`, `scan`, `reader`, `security_mode`, `identity` | 2,154 | 55 | 0 |
| `acquisition`, `adoption`, `readings`, `factory`, `keys`, `facts` | 1,861 | 18 | 0 |
| `profile_store`, `profile`, `controls`, `objects`, `datapoint_catalog`, `datapoint_types`, `tables`, `table_data`, `table_image` | 1,745 | 24 | 0 |
| `masks/access`, `catalog`, `filter_table`, `master_store`, `master_update`, `memory_tables`, `model`, `registry`, `resources`, `router_state` | 3,260 | 57 | 3 |

The 3 timeouts are in `masks.access.DeviceAccess._memory_request`. Mutant `#25` (`<=` in the loop bound) is an endless loop. Mutants `#62` and `#63` accept a reply of the wrong length, so the loop does not advance.

| Category | Count (about) | Reason |
|---|---|---|
| Text of technical log and error messages | 30 | `log.info` and `log.exception` texts of `scan` and `discovery`, and English technical texts. Tests check the error type or the catalogue entry. |
| Default byte order, codec and JSON option | 30 | `'big'` is the default. `'UTF-8'` is the same codec as `'utf-8'`. `encoding=None` uses the locale. `ensure_ascii=None` acts as `False`. |
| File names that differ only in case | 15 | `'ACTIVE.JSON'` finds `active.json` on APFS. The names of the temporary `.tmp` files are not read. |
| Defaults of xknx and of `dict.get` or `getattr` that no input reaches | 25 | `start_index=1`, `object_index=0` and `property_index=0` are the xknx defaults. `getattr(reply, 'return_code', default)` runs only after an `isinstance` check. |
| Equivalent string helpers | 20 | `split` and `rsplit` variants give the same part. A tag has one `}`, an application id has one `_`, and a DPT label has one dot. A local object key never holds a slash. |
| Copies of data that nobody changes | 10 | `read_profile` already returns a deep copy, so `copy.copy` in the store changes nothing. |
| Initial values and values that no caller reads | 10 | `SwitchControls` sets `_epoch`, `_cached_model` and `_bindings` again in the first `_sync`. `group_addresses` and `tables=` of the adoption calls are not read for these inputs. |
| `None` against `False` and other falsy values | 5 | The same branch runs. |
| Guards that another check repeats | 5 | `address <= limit`: the check `address + count > limit` refuses the same value. `range(9)` over a byte adds no bit. |
| Unspecified choice | 2 | `adoption.sync_links_from_device`: the data type of a new group comes from `fallback.get(n) or wanted.get(n)`. The two differ only for an object number with several references, and no rule says which wins. |

### Fixed findings

The helpers first wrote the bugs as `xfail(strict=True)` tests. Decision of the user: fix bugs and dead code before the next round.

| Place | Finding | Fix |
|---|---|---|
| `acquisition.adoption_from_report`, `adoption_from_stored`, `adoption_from_identity`, `facts.merge_device_state` | `AdoptionError(str(error))` and `_problem('corrupt', str(error))` lost the source of a translated text. This was the open finding of round 5a. | `message(error)` keeps the source. Tests use `refused(AdoptionError)`. |
| `adoption.sync_links_from_device` | A device object that the application does not know, linked to an unknown group, raised `KeyError` at `wanted[number]`. | `wanted.get(number)`. The new group then has no data type. Test: `test_an_object_of_the_device_that_the_application_does_not_know_does_not_stop_the_synchronisation`. |
| `controls.discover_switches` | A switch and its status object both without a group address gave `None == None`. The reason "Switch address and status address are the same" hid the real reason. | Only two equal addresses count. Test: `test_the_reason_of_a_missing_status_address_is_not_hidden_by_a_missing_command_address`. |
| `DeviceProfileStore.write_reading`, `with_reading`, `render` | The store wrote the reading of another device. Every later read then refused the file as damaged. | `_own_reading` refuses it with "The reading belongs to another device." Tests in `TestWriteReading`. |
| `DiscoveryService.start` | `$` in the line pattern also matched before a trailing newline, so `'1.1\n'` passed and every probe failed. | `fullmatch` without anchors. |
| `DiscoveryService._load` | A JSON file that holds no object (`[]`, `5`, `null`) raised `AttributeError`. | It is ignored like any other damaged file. |
| `discovery._optional_serial_number` | `reason or type(reason).__name__`: an exception object is always true, so the log note never named the class. | `str(reason) or type(reason).__name__`. |
| `tests/devices/test_discovery.py`, `test_masks_access.py`, `test_masks_resources.py` | Six parametrize ids held brackets or backslashes. | Fixed ids or `ids=safe_id`. |

### Removed dead code

| Place | Reason |
|---|---|
| `devices/reading_import.py` | No caller in `src/`, `scripts/`, `docs/` or `frontend/`, and no plan. Decision of the user: remove it. |
| `keys.identify_import` | No caller. Only old tests used it. |
| `keys.with_device_keys`, the second identity check and `seen` | The first check already requires that the identifier is valid and equals the dict key. Dict keys are unique. |
| `table_image._words` | No caller. The schemas import `_words` from `devices/tables.py`. |
| `adoption._remove_device_objects`, `if old is None: return False` | Both callers pass an existing device. |
| `SwitchControls.read`, the fallback text | `discover_switches` sets a reason on every path without a status address. |
| `masks.memory_tables.ByteTables.details` | No caller. |
| `masks.access.DeviceAccess.loaded`, entry `1` of `names` | The method returns at state 1. |
| `factory.IDENTITY_TIMEOUT_SECONDS`, `security_mode.STATES`, `reader.PID_PROGRAM_VERSION`, `reader.PID_LOAD_STATE_CONTROL` | No reader. |

### Kept on purpose

| Place | Reason |
|---|---|
| `masks.catalog.MaskCatalog.error` | A helper reported it as dead. If the local mask data is broken, `discovery.DiscoveryService._inspect` sets it. |
| `masks.router_state.forwarding_effect`, the mode branches | `read_router_state` writes `decoded: None` until the Lc_12 bits are verified. This is planned work. |

### Observations

| Place | Observation |
|---|---|
| `identity.attach_serial_identity` | A device without `application` and with a `product_source` other than `identity` raises an untranslated `ValueError` from a tuple unpacking. A `serial_number` that is no hex text raises the `ValueError` of `bytes.fromhex`. |
| `masks.resources.ResourceAccess.address` | A `Pointer` location ignores its `StartAddress`. No bundled mask has one. |
| `masks.catalog._communication_tables` | Resource names come from `definition.iter()`, so a legacy `HawkConfigurationData` counts. No bundled mask is affected. |
| `masks.master_update._unconfirmed_removal` | `t() + ' ' + t()` gives a plain `str`, so the message loses its source. |
| `masks.resources.exact(None, n)`, `MaskCatalog.from_products` with a `str` path | Raise `TypeError` or `AttributeError`. Every caller passes bytes or a `Path`. |

## Round 7b: the mask folders of `devices/masks/`

Round 7b covers all nine mask folders: `system1`, `system2`, `system7`, `system_b`, `system300`, `cemi_server`, `dummy`, `iot_point_api` and `iot_router`. The planned round 7c is part of it, because the folders hold mostly data. The files `mask_*.py`, `definitions.py` and `schema.py` of most families have no mutants.

Result (mutmut, 22 December 2026): 3,485 killed, 65 survived, no timeouts, none without tests. The tests are in `tests/devices/`: 1,270 tests in 29 files. Three helper runs measured the modules first. mutmut gave the same counts, apart from the fix in `iot_point_api`. mutmut first marked 5 mutants as suspicious. A single rerun killed all 5.

| Group | Killed | Survived | Timeouts |
|---|---|---|---|
| `system7` (`layout` has 1,081 mutants) | 1,812 | 20 | 0 |
| `system_b`, `system300` | 1,165 | 30 | 0 |
| `system1`, `system2`, `cemi_server`, `dummy`, `iot_point_api`, `iot_router` | 508 | 15 | 0 |

| Category | Count (about) | Reason |
|---|---|---|
| Default byte order | 21 | `'big'` is the default of `int.from_bytes` and `int.to_bytes`. |
| Equivalent `split` variants | 9 | A tag holds at most one `}`, so `rsplit('}', 1)`, `rsplit('}')` and `split('}', 1)` give the same local name. |
| Text of technical errors and report notes | 13 | English `ManagementConnectionError` and `ValueError` texts, and the fixed reason of the dummy report. |
| Arguments and defaults that no code reads | 10 | `object_index` does not read the profile for the `Property` space. `zip(strict=None)` acts as `strict=False`. `snapshot.get("segments", [])` against `None` gives the same refusal. |
| Bounds that no input reaches | 10 | An odd last byte is dropped by `_words` either way. Address 65536 leaves no valid size. The index of a `PropertyDescriptionRead` never equals the index of a `MemoryRead`. `range(start, start)` is empty. |
| Same value | 2 | `/ 2` against `// 2` for a hex text of even length. `'UTF-8'` is the same codec as `'utf-8'`. |

### Fixed findings

| Place | Finding | Fix |
|---|---|---|
| `iot_point_api.reader.decode_json` | `UnsupportedLayout` is a `ValueError`. The `except` clause caught the refusal "Duplicate JSON key." and raised "Invalid IoT JSON representation." instead. | `except UnsupportedLayout: raise` comes first. Test: `TestDecodeJson::test_a_repeated_key_is_named_as_such`. |

### Kept on purpose

| Place | Reason |
|---|---|
| `DECLARED_MASKS`, `READ_MASKS`, `IMPLEMENTATION_STATUS`, `MEDIUM`, `MANAGEMENT_MODEL` in the `schema.py` files | No code reads them. They exist in all nine families, and `docs/developer/source-structure.md` names them as the inventory of a family. They have no mutants. |

### Observations

| Place | Observation |
|---|---|
| `system7.layout.validate_supplemental_evidence` | A `data_hex` that is no hex text raises the untranslated `ValueError` of `bytes.fromhex`. The caller `decoding._as_snapshot_error` wraps it. |
| `system2.reader`, `read_program` and `read_order` | The real BCU2 masks declare their resources without `MgmtStyle`. Only a synthetic mask in `TestLsmResources` reaches the `lsm` branch. |

## Round 8: `projects/`

Round 8 covers the 33 modules of `projects/` with mutants. `projects/cli/` holds only argparse and printing and gets no tests.

Result (mutmut, 22 December 2026): 17,130 killed, 226 survived, 2 timeouts (detected), none without tests. The tests are in `tests/projects/`: 3,922 tests in 33 files. Every project is built in `tmp_path`. Four helper runs measured the modules first. mutmut gave the same counts, apart from the modules with fixes or removed dead code. A new test killed the 9 survivors of the new `ValidationError` branch of `format.validate_references`. A single rerun killed the one suspicious mutant.

| Group | Killed | Survived | Timeouts |
|---|---|---|---|
| `room_templates`, `function_templates`, `function_groups` | 3,717 | 22 | 0 |
| `documents`, `format`, `model`, `storage`, `catalog`, `changes`, `editing`, `details`, `setup`, `reading_age`, `context`, `fresh_start` | 4,592 | 58 | 0 |
| `parameter_channels`, `parameter_search`, `parameter_objects`, `object_flags`, `object_texts`, `adoption`, `dummies`, `custom_addresses`, `logic_cases` | 4,166 | 92 | 0 |
| `functions`, `addressing`, `linking`, `linking_batch`, `focus`, `draft`, `spaces`, `matrix`, `dry_run` | 4,655 | 54 | 2 |

The 2 timeouts are endless loops in `spaces._new_identifier` (`#4`, `#5`).

| Category | Count (about) | Reason |
|---|---|---|
| Defaults of `dict.get` and `next` that no input reaches | 80 | The key is always present. For example, a model needs `flags`, `RoleBinding.objects` has no default, and every room has its identifier. |
| Values that no caller reads | 25 | Examples are unused key fields and node ids of a named module. The CSV of a document leaves out its head fields. The digest of a preview token hides its key names. |
| Same result on another path | 30 | A template has one required role, and a block of ten starts at a multiple of 10. Ties of a choice give the same result. `None` acts as `False`, and `""` acts as `"XXXX"`. |
| Copies of data that nobody changes | 15 | `copy.copy` against `copy.deepcopy` of flat dictionaries or of a value that is already a copy. |
| Codec, JSON options and file names | 25 | `'UTF-8'` is the same codec. `encoding=None` uses the locale. `ensure_ascii=None` acts as `False`. `.TMP` is never read, and APFS is not case-sensitive. |
| Equivalent string helpers | 15 | `split` and `rsplit` variants: an object id has one slash, and a tag has one `}`. `lower()` after a replacement of `SS`. |
| Text of technical errors and log notes | 10 | English `TypeError` texts and `log` notes. |
| Arguments that the called code does not read | 8 | `plan_link` ignores `group`. The `memo` of `focus._candidates` is never used, because the anchor always has an address. |
| Guards that another check repeats | 5 | In `allocate_block`, `base + size - 1 <= LAST_CONSUMER` repeats `all(part in free_tens ...)`. |
| Unreachable branches | 5 | An adopted proposal is never offered again. `mkdir(parents=...)`: the project folder always exists. |

### Fixed findings

The helpers first wrote the bugs as `xfail(strict=True)` tests. Decision of the user: fix bugs and dead code before the next round.

| Place | Finding | Fix |
|---|---|---|
| `format.validate_device_identities` | xknx raises `CouldNotParseAddress`, which is no `ValueError`, for text that is no address. It left `read_project`, `encode_project` and `ProjectStore.save` untranslated. | The `except` also catches `CouldNotParseAddress`. Test: `TestDeviceIdentities` (11 cases). |
| `format.validate_references` | `ProjectFormatError(str(invalid))` lost the source of a translated text. A pydantic `ValidationError` gave its English text. | `message(invalid)` keeps the source. A `ValidationError` gives "Invalid project structure: {details}", as `_validate_shape` does. Tests in `TestValidateReferences`. |
| `draft.DraftStore._load` | A draft file with JSON that is no object raised `AttributeError`. The store was not built. | The file is moved aside like any damaged file. Test: `TestPersistence` (4 cases). |
| `documents._room_entry` | The sort read the name of every device before the filter for unknown devices, so it raised `KeyError`. | The filter runs before the sort. |
| `dummies.next_dummy_address` | `$` also matched before a trailing newline, so `'0.0\n'` gave the address `'0.0\n.1'`. | `fullmatch` without anchors. |
| `object_texts._waiting_devices` | The placeholder was searched in `obj.text + obj.function`, so the join of the two texts made a false placeholder. | Each text is searched on its own. |

### Removed dead code

| Place | Reason |
|---|---|
| `room_templates.apply_template` | No caller. The web route uses `commit_template`. The tests call `_plan` and `_reviewed` through a small helper. |
| `parameter_channels.intent_options` | No caller. The web route uses `device_intent_options`. The tests call `_driver` and `_options_of` through a small helper. |
| `ProjectModel.raw_dpt` | No caller. |
| `function_templates.FREE_DPT` | No reader. |

### Kept on purpose

| Place | Reason |
|---|---|
| `room_templates.mark_override` | No caller yet. `_overrides` reads the field. The interface design plans this feature: "Keep local overrides when templates change". Decision of the user: keep it. |
| `linking.plan_link`, parameter `group` | Never read. Round 11 removed it. |
| `format.json_schema` | No caller in `src/`, but it produces `docs/developer/projects/project-format.schema.json`. |

### Observations

| Place | Observation |
|---|---|
| `function_groups._save_definitions`, `_build`, `room_templates._saved`, `_invalid_field`, `ApplyConflict` | `EditError(str(...))` and `"; ".join(...)` give a plain `str`. The text is already in the user's language, so only `english()` and `refused()` are affected. |
| `model.ObjectInfo.label` | The German word "Objekt" is fixed in the code and does not use `t()`. |
| `model.fill_text_parameter` | With several `{{0:default}}` in one text, all take the default of the first. No rule says which is right. |
| `draft._open_part` | `_plan_label(plan, base, self._base)` names the same model twice. |

## Round 9: `simulation/` and `diagnostics/`

Round 9 covers the device models in `simulation/`, their adapters in `simulation/adapter/` and the analysis helpers in `diagnostics/`.

Result (mutmut, 22 December 2026): 14,675 killed, 1,135 survived, 19 timeouts (detected), none without tests. The tests are in `tests/simulation/` and `tests/diagnostics/`: 1,989 tests in 29 files. All products, archives and devices are built in memory or in `tmp_path`. Four helper runs measured the modules first. mutmut gave the same survivors, apart from the functions with fixes or removed dead code.

| Group | Killed | Survived | Timeouts |
|---|---|---|---|
| `activation`, `archive_rehearsal`, `capture`, `download_reference`, `ets_reference`, `properties` in `diagnostics/`, and `simulation/logic` | 3,787 | 164 | 1 |
| `virtual_device`, `virtual_partial`, `virtual_transport`, `coupler`, `adapter/virtual_cemi`, `adapter/virtual_download` | 3,599 | 262 | 4 |
| `system7`, `system1`, `system2`, `system300` and their adapters | 3,388 | 215 | 3 |
| `download`, `transport`, `system_b`, `system_b_reading`, `partial`, `adapter/management`, `adapter/simulator`, `adapter/system_b` | 3,901 | 494 | 11 |

The memory guard ended 11 of the timeouts. 5 of them in `download._dispatch` (`#236` to `#239`, `#244`) accept an allocation of up to 4 GB. The 3 in `system7.load_data` and the 3 in `virtual_partial.verify_retention` are endless loops that fill the memory. The CPU limit ended the other 8. They wait for an answer or a load state that never comes, or loop over a stream without progress.

| Category | Count | Reason |
|---|---|---|
| Text of technical errors and report texts | 880 | English `require` and `check` texts, and the `limitations`, `reason`, `scope` and `model_assumptions` texts. Tests check the error type or the catalogue entry. |
| Equivalent logic | 68 | `split` and `rsplit` variants, a slice that is longer than its used part, `copy` against `deepcopy` of flat data, and values that are read only as true or false. The `SystemBDevice` override of the identity and of standard reads answers like the base class. |
| Default byte order | 62 | `'big'` is the default. |
| Guards that another check repeats | 41 | `encode_request` and `decode_request` check the same length and count. A rehearsal transfer holds at most 6 bytes, so the limits 16 and 17 give the same bytes. |
| Defaults and arguments that no code reads | 37 | `property_index=0`, `count=1`, the default of `get('Access')`, and the fields that `authorize` does not read. |
| Values that every path overwrites | 20 | The initial status and the report flags that `DownloadWorkflow.run` sets again. |
| Placeholder values of translated texts | 8 | Tests check that a text is translated, not each value in it. |
| File names | 8 | APFS is not case-sensitive. No code reads the name of a temporary file. |
| JSON options | 6 | Readers use `json.loads`. |
| Unreachable branch | 5 | "Unknown virtual property" in `VirtualDevice.dispatch`: `description` already refuses each other property. The branch stays as a guard. |

### Fixed findings

The helpers first wrote the bugs as `xfail(strict=True)` tests.

| Place | Finding | Fix |
|---|---|---|
| `system7.System7Device.execute` | Each memory write at `0104h` counted as an M112 control block. Masks with PID 5 load controls, BCU1 and BCU2 have plain memory there. A valid BCU1 download that changed a parameter at `0104h` failed. | The branch needs load state machines and a mask without property controls. The mask decides, not `memory_mapped` of the context: `programming/virtual.py` uses mask 0705 with `memory_mapped = False` and still writes to `0104h`. Tests: `test_a_parameter_in_the_application_id_block_is_downloaded`, `test_a_direct_write_at_0104_is_no_control_block`, `TestPropertyModeMemoryAt0104`. |
| `coupler.CouplerDevice` | Masks 0912 and 091A read `GroupFilterTableLoadStatus` through a property. The model had no `property` method, so the offline reading raised `AttributeError`. | The model answers the object list and the load state of the router object. It always reports Loaded (model assumption, see `docs/developer/status.md`). Tests: `TestOfflineBackendReading`, `TestProperties`. |
| `system_b.SystemBDevice._model_mcb` | A load plan that writes PID 27 of object 5 raised `KeyError`. None of the 29 local applications has such a step. | A missing description starts like the one of object 4, with one element. Test: `TestSecondProgramDescriptor`. |
| `tests/configuration/test_derivation.py` | The tests depended on the 50 ms limit of one formula. On a busy machine a result was missing, and a test failed with `KeyError: 'variation'`. | A fixture sets the limit to 1 second. `test_script_engine.py` tests the limit itself. |

### Removed dead code

| Place | Reason |
|---|---|
| `download.SimulatedSystemBDevice._dispatch`, branch `ObjectType` | `exchange` encodes and decodes the request first, so it arrives as `ReadProperty` of PID 1. |
| `download.SimulatedSystemBDevice._dispatch`, `start == 0` for PID 71 | Element 0 returns earlier. |
| `virtual_device`, the values of `kinds` in `description` and `width` in `execute_journey` | No code read them. |
| `diagnostics/specifications.py`, `scripts/verification/audit_download_specifications.py` | The audit read `tests/specification/test_requirements.py`, which no longer exists. Decision of the user: remove both. |

### Observations

| Place | Observation |
|---|---|
| `system2.coupled_lsms` | The bundled mask definition 0025 has no `MgmtStyle`, unlike 0020 and 0021. A BCU2 with this definition is refused. A helper reported this. It is not checked against real master data. |
| `system300.System300Device._read_property` | A read of element 0 with a count other than 1 is not pinned. No caller sends it. |

## Round 10: `programming/`

Round 10 covers the job service, the release gate, the real and the local backends, the adapters and the command line client in `programming/`.

Result (mutmut, 23 December 2026): 9,717 killed, 569 survived, 2 timeouts (detected), none without tests. mutmut reported two of the killed mutants as suspicious (`service.batch_report#21`, `gate_report.open_project_configuration#9`). Both were killed when they ran alone. The tests are in `tests/programming/`: 1,410 tests in 14 files. Four helper runs measured the modules first. mutmut gave the same survivors, apart from the functions with fixes.

| Group | Killed | Survived | Timeouts |
|---|---|---|---|
| `release_gate`, `gate_report`, `scope` | 2,424 | 159 | 0 |
| `adapter/system_b`, `adapter/system7`, `cli` | 2,184 | 294 | 2 |
| `service`, `execution_registry` | 2,610 | 58 | 0 |
| `job`, `orders`, `offline`, `virtual`, `backend`, `execution_policy` | 2,499 | 58 | 0 |

The CPU limit ended the two timeouts in `RealSystemBAdapter._observe_io_list` (`#8`, `#9`). The element count then comes from bytes of the list, and the set of all indexes becomes huge.

| Category | Count | Reason |
|---|---|---|
| Text of technical errors and report texts | 330 | English `require` texts, the prose of the release gate report, `model_assumptions` and two refusals of the command line. Tests check the error type or the exit code, and that nothing was sent. |
| Help texts of the command line | 61 | `help`, `description` and `metavar`. `default=None` is the default of argparse. |
| File names | 36 | APFS is not case-sensitive. The tests kill these mutants on a case-sensitive file system. |
| JSON options | 33 | Readers use `json.loads`. |
| Values that no code reads, or reads only as true or false | 25 | `validate_write_data` ignores the object index and the access levels. `download_mode` is always in the plan. `save_reading` ignores the application with `activate=False`. |
| Internal keys | 20 | `_baseline_key` compares only keys that the same code built. |
| Defaults of other libraries | 19 | `object_index=0`, `start_index=1`, `count=1`, and `response_limit=16` of `APDUCapacity`. |
| `split` and `rsplit` variants | 16 | The ids hold one `_`, the codes one `:`, and an XML tag one `}`. |
| Default byte order | 13 | `'big'` is the default. |
| Same result on another path | 13 | `break` and `return` both run the `finally` block. `urllib` normalizes header names. A digest is overwritten later. |
| `mkdir(exist_ok=...)` | 3 | The name of the job folder is a new random id. |

### Fixed findings

The helpers first wrote the bugs as `xfail(strict=True)` tests.

| Place | Finding | Fix |
|---|---|---|
| `adapter/system7.RealSystem7Execution` | PID 56 is a length field, and 15 is the standard frame. The code compared it with 16 APDU octets, so it refused a device that reports 15. | The limit is 15. The user approved this limit for real jobs. Test: `test_a_device_that_reports_the_standard_frame_is_accepted`. |
| `service.Programming._review_plan` | A simulated batch job stopped after a change of the bus connection. | Only a real job binds the connection. A simulated plan holds `offline`. |
| `release_gate.assess_baseline` | A capture without a usable start or end time raised an error. | The gate stays closed with the reason `unreadable_capture`. |
| `gate_report.recent_history_snapshots` | A history file without an object, or with an empty `snapshot`, raised an error. | The report skips the file. Test: `test_a_file_that_holds_no_object_is_skipped`. |

### Removed dead code

| Place | Reason |
|---|---|
| `service.Programming.prepare_publication`, parameter `source` | The method never read it. |

### Observations

| Place | Observation |
|---|---|
| `virtual.VirtualProgrammingBackend` | It inherits the real `diagnose`. The model does not know all properties that `diagnose` reads and answers "Unknown model property". A failed job then stores `diagnostic_error` instead of a diagnosis. |
| `offline.OfflineProgrammingBackend.execute` | It calls the journal only for couplers. A simulated job that fails ends as `failed_before_write`, also after simulated writes. |
| `test_end_to_end.py` | 8 whole flows over the HTTP interface with the marker `e2e`. They do not count for the mutation runs. |

## Round 11: `web/`

Round 11 covers the HTTP interface: the app, the shared context, the launcher, the virtual device server and all routes. It is the last package.

mutmut skips each function with a decorator, so stock mutmut makes 2,551 mutants here and none for `routes/building` and `routes/links`. `scripts/verification/mutmut_nested.py` also mutates the routes inside `register(app, web)`. That gives 5,975 mutants. Two rules follow. A test must build its app itself, because mutmut selects the mutant when `register` runs. A run is slow (88 minutes with 4 workers), because each mutant of a route runs all tests that call the `register` of its module.

Result (mutmut, 23 December 2026): 5,837 killed, 129 survived, 9 timeouts (detected), none without tests. mutmut reported one of the killed mutants as suspicious (`routes.logic.document_head#16`). It was killed when it ran alone. The tests are in `tests/web/`: 1,397 tests in 19 files, and 3 tests with the marker `e2e`. Four helper runs measured the modules first. mutmut gave the same survivors, apart from the functions with fixes.

| Group | Killed | Survived | Timeouts |
|---|---|---|---|
| `routes/devices`, `routes/links` | 1,442 | 30 | 0 |
| `routes/bus`, `routes/commissioning`, `routes/programming`, `routes/jobs`, `routes/dummies`, `i18n_route` | 1,366 | 33 | 0 |
| `routes/project`, `routes/functions`, `routes/logic`, `routes/building` | 1,570 | 16 | 0 |
| `context`, `app`, `launcher`, `virtual` (`models` has no mutants) | 1,459 | 50 | 9 |

The 9 timeouts are in `Launcher._lifespan`. These mutants never answer the start or the end of the server, and the test waits for the answer.

| Category | Count | Reason |
|---|---|---|
| Case of a header or host name | 28 | HTTP ignores it. |
| Log messages and one technical error | 27 | No text for users. |
| Same result on another path | 23 | For example, `expected_serial` is only read with a pending identity. The model holds the same data as the store. |
| File names | 12 | APFS is not case-sensitive. |
| Defaults of the libraries and of own functions | 9 | `FileResponse` finds the media type by the file name. 307 is the default of `RedirectResponse`. |
| Arguments that no code reads | 6 | `save_reading` ignores the application with `activate=False`. |
| JSON options | 5 | Readers use `json.loads`, and `ensure_ascii=None` acts like `False`. |
| `split` variants | 5 | Only the first part is read. |
| Placeholder values of translated texts | 4 | Tests check that a text is translated, not each value in it. |
| Name of the static mount | 4 | No code reads it. |
| Only the cost changes | 4 | An early call fills a cache, or facts are collected that the document does not use. |
| Unreachable default | 2 | `object_view` runs only after a successful change. |

### Fixed findings

The helpers first wrote the bugs as `xfail(strict=True)` tests.

| Place | Finding | Fix |
|---|---|---|
| `launcher.Launcher` | Two changes of the project at the same time left one project app open. | A lock allows one change at a time. Tests: `test_two_opens_at_once_leave_no_app_behind`, `test_a_close_during_a_switch_waits_and_closes_the_new_project`. |
| `routes/bus`, `POST /api/scan` | A scan started during a refresh, a batch job or a programming job. | The route uses the same check as the other bus actions. Test: `test_a_running_refresh_or_job_refuses_the_scan`. |
| `routes/bus.known_observation` | The 404 text had quotation marks, because `str(KeyError)` is the `repr` of the text. | The route takes the text from the error. |
| `routes/project`, `routes/logic` | In an app without a project file, five read routes failed with status 500. No caller builds such an app today. | Four routes refuse with 409. The list of test cases reads the project model. |

### Removed dead code

| Place | Reason |
|---|---|
| Field `group` of `LinkRequest`, parameter `group` of `linking.plan_link` | No code read it, and neither the interface nor the contract sent it. The server now refuses it with 422. |
| `routes/devices.adopt_product_data`, second check for a read-only project | `configuration_write_allowed` refuses one line earlier. |
| `app.py`, names imported only for tests | No test imports them. |
| `Launcher._switching` as a flag | It was never read. The lock now has this name. |

### Change after the round

`programming/virtual.py` is now the test double `tests/programming/virtual_tunnel.py` (decision of the user). `Programming.backend` never reached it, because each simulated context comes from `offline_executions()`. A simulated job with another context is refused: `test_a_simulated_job_never_runs_with_another_context`.

### Tests of the API contract

`test_api_contracts.py` compares path, status, request model and example of all 109 endpoints with the real routes. For 79 of them it also checks a real answer. `NO_LIVE_ANSWER` names the other 30.

### Observations

| Place | Observation |
|---|---|
| Language of the process | Some tests set the language and did not reset it. Only the second run in one process failed, as in mutmut. `tests/web/conftest.py` now resets it for each test. |
| `app.state.publish_bus_event`, `create_app(bus=False)` | Only tests use them, since the demo servers are removed. |
| `POST /api/draft/links` | It checks the origin only with an own address. A test pins this. |

## Start of the application and real bus adapter

A check after round 11 showed code without any test. The tests for the code that writes to real devices, and for the start of the server, were added on 23 December 2026. No test opens a socket.

| Module | Killed | Survived | Timeouts | Tests |
|---|---|---|---|---|
| `__main__` | 57 | 0 | 0 | `tests/test_main.py` |
| `commissioning/adapter/xknx` | 255 | 3 | 4 | `test_adapter_xknx.py` |
| `commissioning/new_devices` | 697 | 17 | 2 | `test_new_device_queries.py`, `test_new_device_reports.py`, `test_service.py` |
| `commissioning/new_device_button` | 179 | 2 | 0 | `test_new_device_reports.py` |
| `commissioning/device_jobs` | 112 | 12 | 0 | `test_service.py`, `test_new_device_queries.py` |

mutmut measured all five modules. 22 of the killed mutants were killed in a second run on their own, after the last tests. The 6 timeouts remove a time limit, and the test then waits for an answer that never comes.

| Category | Count | Reason |
|---|---|---|
| Internal keys | 10 | `basis` compares only keys that the same code built. |
| Defaults for fields that are always there | 6 | Each reading holds `serial_address_read` and `responses`. No serial number is `XXXX`. |
| Defaults of xknx | 4 | `start_index=1` and `count=1`. |
| Same result on another path | 11 | `verified` is already false. `most_common(1)` and `most_common(2)` have the same first entry. With a given serial number, `check_new_identity` does not read the plan. A simulated review does not need the bus. |
| Constants | 3 | Two default timeouts of 5 seconds, and the factor 10 for the router. |

The tests also closed gaps that round 3 did not name. The report says `delivery_unknown` before the write of the button path goes out. `verified` and the identity are in the report of each finished job and recovery. The search for the programming button sends only a read request. No bug was found.

### Code that still has no tests

| Place | Mutants | Reason |
|---|---|---|
| `commissioning/cli`, `configuration/cli/build_image`, `configuration/cli/decode`, `products/cli/collect`, `products/cli/register_conversion`, `projects/cli/settings` | 1,316 | Command line: arguments and output. The logic behind it has tests. |
| `transport`: `request_description`, `enable_frame_log`, the adapter factories, `wait_for_new_epoch`, `_tcp_opens` | 123 | Needs a real gateway, or only passes a call on. |
| `products/collection.sha256` | 1 | Only the command line calls it. |

The results of the rounds were measured at different times. No single run over all packages exists for the current state.

## Fixed bugs

| Test | Finding | State |
|---|---|---|
| `tests/transport/test_knxnetip_description.py::TestReadGatewayDescription::test_tunnelling_slots_are_listed_in_address_order` | `_slots` sorted the tunnel slots by their text, so 1.1.10 came before 1.1.9. | Fixed: the sort key is the 16-bit address. |

After the fix, `knxnetip_description.x__slots__mutmut_12` and `_14` (sort without a key) are equivalent. xknx delivers the slots with `IndividualAddress` keys, and these sort by their number.
