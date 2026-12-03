# Set up your first project

[Manage projects](README.md)

Use guided setup to bring an existing KNX installation into KNXplain and
see its devices by room. Have the IP address of your KNX/IP gateway and
the `.knxprod` files for your devices ready. You can also
[try KNXplain offline](../tutorials/first-virtual-review.md).

## Connect and find your devices

1. [Create and open a project](README.md#create-a-project). In **Rooms**,
   choose **Start setup**.
2. In **Gateway**, enter the IP address of your KNX/IP gateway and save it.
3. In **Product data**, [upload the manufacturer files](../products/README.md).
4. In **Bus search**, enter the KNX line you want to scan in **Line
   (area.line)** and choose **Search the bus**. Check the addresses in the
   results. The search only reads the devices.
5. In **Adopt devices**, choose **Adopt into the project** for each device
   you want to add. If you see **Adopt without manufacturer data**, check
   that you uploaded the matching product file. KNXplain reads devices as
   it adds them.

Use **Next** in the setup bar to move between steps.

## Keep the existing configuration and organize rooms

1. In **Start mode**, select **Adopt the existing configuration** and
   choose **Apply start mode**. This uses the device readings and links
   as your starting point.
2. In **Building**, create your floors and rooms.
3. In **Assign devices**, move each device to its room.
4. In **Functions**, review suggested functions for the links KNXplain
   found. Confirm the ones you recognize or [create a function](../configuration/link-functions.md).
   Choose **Finish setup** when you're done.

You can now open a room to find its devices and functions. If you want
to rebuild the installation's links in KNXplain, **Relink, keep parameters**
keeps device settings as the starting point. **Start fresh** starts from
manufacturer defaults. Both options back up the project before removing
its saved group addresses, links and functions.

[Prepare a parameter change](../configuration/guide.md) ·
[Review and run jobs](../programming/review-and-run.md)
