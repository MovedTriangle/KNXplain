# Architecture decision records

Each record has a running number and a file name that names its subject. It states its status,
context, decision, rationale and consequences. Follow links between records to see where a later
decision changes an earlier one. Add new records with the next free number.

| No. | Decision | Status |
| --- | --- | --- |
| ADR-001 | [Update mask master data through an explicit CLI command](ADR-001-mask-master-data-update-cli.md) | Accepted and implemented |
| ADR-002 | [Support communication tables through mask-declared formats](ADR-002-communication-tables-all-masks.md) | Accepted and implemented |
| ADR-003 | [Resolve property reads to the device's runtime object indices](ADR-003-property-reads-runtime-object-index.md) | Accepted and implemented |
| ADR-004 | [Evaluate product parameter formulas in an isolated JavaScript engine](ADR-004-parameter-formula-evaluator.md) | Implemented |
| ADR-005 | [Use explained invalid memory values as evidence of inactive parameters](ADR-005-inactive-parameters-memory-evidence.md) | Accepted and implemented |
| ADR-006 | [Derive memoryless selectors from communication object evidence](ADR-006-memoryless-selectors-object-evidence.md) | Accepted and implemented |
| ADR-007 | [Connect to the KNX gateway on the first bus action](ADR-007-gateway-connection-on-demand.md) | Accepted and implemented |
| ADR-008 | [Keep partial and difference downloads separate and never fall back to a full download](ADR-008-partial-and-difference-downloads.md) | Accepted and implemented (simulation only) |
| ADR-009 | [Do not derive MCB segment addresses from PID7 and segment sizes](ADR-009-mcb-addressing-without-derived-layout.md) | Accepted and implemented |
| ADR-010 | [Select the executor family by management model](ADR-010-executor-selection-by-management-model.md) | Accepted and implemented |
