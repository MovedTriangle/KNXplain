# Understand the values shown for a device

[Prepare device changes](README.md)

When you open **Device parameters**, check where the value comes from before
deciding what to change.

| Value | What it tells you |
| --- | --- |
| Manufacturer default | The starting value defined by the manufacturer. |
| Device reading | The value KNXplain found the last time it read the device. Check the timestamp, especially if someone has worked on the installation since then. |
| Draft | The value you want the device to use after programming. It appears in **Jobs** as a proposed change. |

For example, the manufacturer might set a light to switch off after 60
seconds. Your last reading might show 90 seconds, and your draft might ask
for 120. The change to check in **Jobs** is 90 → 120.

If a device value is **Unknown**, KNXplain has no confirmed value to show
for that parameter. A missing value can also affect which dependent
settings are visible. Check the matching product file and the reading
before using the value as the basis for a change.

[Prepare a parameter change](guide.md)
