# Evaluate product parameter formulas in an isolated JavaScript engine

## Status

The source record was a proposal for approval and records the user selecting the engine. The parameter evaluator was subsequently implemented.

## Context

During A5 step 3, no parameter could be changed on the Busch-Jaeger presence detector `1.1.11` (product `A-3120-32`). Formulas could not be evaluated and required inputs were missing. Product `ParameterCalculation` definitions transform settings to device bytes (`LRTransformation`) and read bytes to settings (`RLTransformation`). The goal is ETS-independent evaluation without device or manufacturer exceptions.

The inventory found 680 formulas in seven products, 51 distinct. They use statements, conditionals, Boolean operators, comments, floating point, `parseInt` and `var`. It found no loops, functions, strings or `Math`.

## Decision

Use one evaluator for both directions in place of `configuration.decoding._arithmetic` and `configuration.calculations.expression`. Evaluate JavaScript with V8 through `mini-racer`, in a fresh context with only declared inputs and no filesystem, network, process or other formula access. Accept only declared direction-specific outputs and validate their types. Integers must be finite and integral, floats finite and in range.

If reverse evaluation is missing or invalid, try inverting the forward function over a finite domain. Accept a unique candidate. Record whether each result came from a forward formula, reverse formula or inversion. Keep ambiguous values unknown and block dependent edits.

## Rationale

ETS uses JavaScript semantics through NiL.JS. A custom interpreter would need to reproduce subtle language behavior, and `js2py` was rejected for performance, maintenance and limitations. A V8 engine covers the observed syntax and future compatible syntax. The selected `mini-racer` 0.14.1 wheel supported the target macOS ARM64 environment and Python 3.15.

## Consequences

- The plan sets 50 ms and 16 MB per formula and at most 4,096 inversion candidates per parameter.
- Memoryless selectors without formulas remain unresolved at this stage (274 of 294 on the subject device). Later decisions cover [object evidence](ADR-006-memoryless-selectors-object-evidence.md) and [inactive parameter evidence](ADR-005-inactive-parameters-memory-evidence.md).
- Product formulas are a scoped exception to the previous rule against script execution. JavaScript is the supported language.

## Verification

Use offline analysis under `scripts/offline/` to compare derived values for `1.1.11`.
