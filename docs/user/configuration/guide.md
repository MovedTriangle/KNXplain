# Prepare a parameter change

[Prepare device changes](README.md)

Use an open project with the matching [manufacturer file](../products/README.md)
and a saved reading for the device.

1. Open **Rooms → Devices** and choose the device to open **Device
   parameters**.
2. Check when the device was last read. If you need a fresh reading, verify
   the target device and connection, then choose **Read again and check the
   draft**. Review which draft changes are still open, already fulfilled or
   dropped.
3. Search for the parameter by name or by its section in the manufacturer
   menu. Enter the desired value and press **Enter** or leave the field.
   For a selection, choose the desired option. **Saved in the draft** confirms
   that KNXplain has recorded the change.
4. Open **Jobs** and expand the matching change to check the device and the
   before and after values. [Run a virtual review](../programming/review-and-run.md#review-a-selection-virtually)
   to try the change.

If a device offers channel proposals, you can configure a channel for a
specific purpose or use another channel as a template. Check the proposed
values, choose whether to copy delays when that option is offered, and select
**Adopt into the draft**.
