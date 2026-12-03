# XML Export and Comparison in Python

The local export helper now exists completely in Python. Packaging and comparing
existing XML needs no C# build, no .NET runtime, and no ETS SDK. The old C# file
is now only an optional reference preparation. It is not a KNXplain dependency.

```sh
.venv/bin/python scripts/offline/export_ets_recipe.py tests/fixtures/specification/1.1.7.zip vorhandene-load-procedures.xml --output-directory /tmp/recipe-export
.venv/bin/python scripts/offline/compare_ets_reference.py tests/fixtures/specification/1.1.7.zip /tmp/recipe-export --output /tmp/recipe-comparison.json
```

`ets_reference.export_recipe_xml` takes over existing XML bytes unchanged,
checks the representation, and writes XML plus an SHA-256 manifest into a new
directory. It never overwrites. The CLI takes the declared comparison
identity from the checked archive. This does not prove the origin of the
supplied XML. The existing comparison still checks identity,
file hashes, and unique PID27 targets.

The Python output explicitly carries `stage=supplied_recipe_xml`,
`source_api=provided_xml`, `collection_method=python_packaging_without_ETS_access`,
and SDK and ETS version `not_accessed`. It is evaluated as `supplied_recipe_compared`.
An actual export through the documented SDK getter stays separate as
`imported_product_recipe`. The combinations of stage and origin
are checked. Mere packaging of manufacturer XML does not count as an ETS observation.
All standard image, wire, and execution releases stay false or null.

This is a direct transfer of the local file writing. It does not transpile the
proprietary ETS SDK. Rewriting the helper does not make the SDK interface or its
ETS host context available. A later Python connection
must still reach this context in a provable way. The Python port does not create
the real ETS import and image evidence that is still missing.

The next work step is therefore the actual ETS data connection or
another reliable reference source. **A C# build is not a required step.**
Existing download locks, the CRC validator, and protected tests stay unchanged.
No real device or bus action and no SDK execution took place.
