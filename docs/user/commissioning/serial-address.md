# Assign an individual address

[User documentation](../README.md)

Use **Bus → Assign address** to change the individual address of a device
in the open project. Have its current identity and intended new address ready.

## Try the address change virtually

1. Select the **Device** and enter its **New address**.
2. Keep **Review virtually** selected and choose **Review address job**.
3. Check the current and new addresses and the effect on the project.
   For a coupler, also check **Tunnel addresses** and **Path**.
4. Confirm the review, choose **Run virtually** and check the result on
   the same page.

## Change the address on the bus

1. Verify the device and gateway on the active connection.
2. Select **Real on the bus** if available and choose **Review address
   job** again. Check the target and any listed network effects.
3. With explicit approval for that exact job, confirm it and choose
   **Change address now**. Check the result on the same page.

If the job was interrupted, check its status first. When KNXplain offers
**Clarify state by reading**, verify the target and connection before
using it. Once the device state is clear, any further address change
requires a new review and explicit approval.

## Address a factory-new device

A factory-new device has the address `15.15.255`. KNXplain can give it an address in
the line of your gateway, by serial number or by programming button. The project does
not change. After the address change, find the device with the bus search and adopt it.

Open the page **Add devices from the bus scan**, step 1 **Scan**. Open the section
**Address a factory-new device** below the scan card.

1. Choose one way to find the device:
   - **Search at 15.15.255** reads the serial number of the new device. This works
     with exactly one new device in the line. The job checks this serial number again
     before it writes.
   - **Enter the serial number** takes the serial number from the type plate or the
     QR code, for example `0083:7B821459`. Spaces, colons and dashes are allowed.
   - **Detect by programming button**: press the programming button of the device.
     KNXplain waits up to 60 seconds. Press the button of one device only.
   The search and the detection only read the bus. When the server refuses a step,
   for example because the bus is busy, its message is shown in the section.
2. Optional: enter the **Target address**, a free address in the line of your
   gateway. The server checks the line and the tunnel address. If you leave the
   field empty, the server takes the first free address in the line of the gateway.
   The preview shows this address before you approve it.
3. Choose how the job runs. **Real on the bus** writes the address. It needs a
   gateway in the project settings. **Simulation: nothing is sent to the bus** runs the job
   on a virtual device. KNXplain never chooses the mode for you.
4. Choose **Show the preview**. Check the current address, the target, the serial
   number, the gateway and the tunnel address.
5. Tick the approval and choose **Write the address now** (or **Run the simulation**).

A preview is valid for one run only. If you change an input, the preview is
discarded. After every run you need a new preview. KNXplain never repeats a run on
its own.

The result is shown as text:

- **The device answers at the target. The address is confirmed.** Choose **Use line
  … in the scan settings** to put the line into the scan settings. Then start the
  scan yourself and adopt the device.
- A factory-new device has no application yet. The scan shows the chip **Choose
  product**. Open **Details** and choose the product. KNXplain lists the products of
  the project product data that fit the manufacturer and the mask of the device. The
  order number of the device preselects one. Then choose **Select for adoption**.
  The project gets the parameters and objects of the product. KNXplain cannot load
  the application into a new device yet. Program the device once with the ETS, then
  read it in KNXplain.
- **Still in programming mode** (button way only): the address is correct. Press the
  programming button of the device once to end programming mode.
- **The state is unknown**: the write started, but its result at the device is not known. Choose **Clarify
  the state by reading**. This only reads the bus and never writes again. Make a new
  preview only after the state is clear.

While a preview is open or a job runs, KNXplain asks before you leave the page.

Details are in the [developer reference](../../developer/commissioning/serial-address.md#factory-new-devices).
