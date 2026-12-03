# Product data reference

[Developer documentation](../README.md) · [Upload manufacturer files](../../user/products/README.md)

Project product files are resolved from `product-data/` in the open project.
The web upload accepts `.knxprod`. The reader also supports `.vd4` and `.vd5`
with application XML, or with an explicitly registered conversion for older
tabular ETS data. The reader and tests live under `src/knxplain/products/`
and `tests/products/`.

## Register an existing ETS conversion

Use the produced `.knxprod` for the corresponding original VD file. The
binding records the supplied source and result by checksum.

```sh
PYTHONPATH=src .venv/bin/python -m knxplain.products.cli.register_conversion original.vd4 converted.knxprod
```

The command validates archive integrity and checks that the application
reader can read the converted data. It stores a copy and its provenance
beside the original in `.knxplain-products/<source-sha256>/` as
`database.knxprod` and `conversion.json`. Changes to the source or stored
result invalidate the binding. A different result cannot overwrite the
existing assignment. The binding records provenance supplied by the
operator. Cryptographic KNX signature verification is outside its scope.

To copy used product files, including registered conversions, into a
project, use the [product collection CLI](../../../scripts/README.md#regular-commands).
