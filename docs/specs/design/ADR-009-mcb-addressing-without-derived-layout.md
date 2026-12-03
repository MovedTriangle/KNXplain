# Do not derive MCB segment addresses from PID7 and segment sizes

## Status

Accepted and implemented.

## Context

An MCB element has eight bytes: segment size (4), CRC control (1), access nibbles (1) and CRC (2). It has no address field (Resources v01.10.01 §4.2.27, Table 12). PID7 holds the absolute address of the allocated resource. It does not give the start of each sub-segment. An early hypothesis derived each address as `PID7 + sum of preceding segment sizes`. The standard does not define this rule.

## Decision

Do not use the sum as a rule. Keep it only as the labelled hypothesis `MCB_CONTIGUOUS_LAYOUT` in `diagnostics/download_reference.py`. `configuration/mcb.py` (`parse_mcb_records`) reads size, CRC, access and control from the raw bytes. The caller states the element count. Reserved bits and size 0 stay visible, and reading them does not imply support. The System 7 path takes addresses from explicit `LdCtrlAbsSegment` declarations in the product data (`devices/masks/system7/layout.py`). The CRC covers the segment memory content from its start.

## Rationale

An address that is only plausible must not decide where a write lands on a real device. Explicit declarations in the product data are traceable to the source. Parsing the raw bytes without interpreting the layout keeps evidence usable without claiming support.

## Consequences

A mask without explicit segment declarations has no derived layout and stays blocked for writing. Promoting the hypothesis to a rule needs a source in the standard or hardware evidence and a new decision. Reference: [load compiler](../../developer/downloads/compiler.md#mcb-addressing) and [CRC conventions](../../developer/downloads/crc-algorithm-conventions.md).
