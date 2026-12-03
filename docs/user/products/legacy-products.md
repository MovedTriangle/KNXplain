# Use an older KNX product file

[Add manufacturer files](README.md)

If your manufacturer only provides a `.vd4` or `.vd5` file, convert a copy
to `.knxprod` so you can upload it in KNXplain.

1. On a Windows computer with ETS installed, open the ETS installation
   folder in File Explorer and find `KnxCvNext.exe`.
2. Drop the older product file onto `KnxCvNext.exe` and follow the conversion
   dialog. Keep the original file.
3. In KNXplain, open **Project → Product data → Upload files** and select the
   resulting `.knxprod`, then choose **Upload**.

If the converter cannot open the file, check the ETS version requirements
and the Manufacturer Tool option in the
[KNX Association conversion guide](https://support.knx.org/hc/de/articles/115002601169-Vdx-Datenbanken-in-knxprod-konvertieren).
