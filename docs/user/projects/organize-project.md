# Organize a project

[Manage projects](README.md)

## Create rooms and move devices

1. Open **Rooms → Building** to add and name floors, rooms or control cabinets.
2. Go to **Rooms** and find the device in its current room or among devices
   without a room.
3. Choose **Move**, then select the destination. The device appears in the
   destination room.

To remove a room, move its devices and remove its functions first. To remove
a floor or building, empty it first. These changes save directly to the
project. They leave the installation as it is.

## Manage trades

Open **Project → Trades** to create or edit categories such as **Lighting**.
Give the trade a main group number and add entries such as **Switching**,
**Dimming** and **Status**. For each entry, choose a datapoint type (DPT) for
the kind of value the devices exchange.

When you choose a trade for a new function, its number becomes the first
part of the new group addresses. You can see the assigned addresses under
**Project → Documents → Address list**. Editing the trade itself changes the
project catalog. To create addresses, [plan a function](../configuration/link-functions.md).

## Change the project settings

Open **Project → Settings** to edit the name, site address or KNX/IP gateway.
After you change the gateway, KNXplain connects to it the next time a task
needs the bus. Clear the gateway to disconnect. If your server supplies the
gateway setting, ask whoever runs KNXplain to change it.
