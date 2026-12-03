# Plan functions and links

[Prepare device changes](README.md)

A function describes what a room should do, such as switching its ceiling
light. A link connects individual KNX communication objects so they can
exchange values on a group address.

## Create a function in a room

1. In **Rooms**, open the room where the function will take effect and choose
   **New function**.
2. Choose the function type and trade, then give the function a name.
3. For each command, choose a **Receiver**, such as the actuator channel for
   the light. Add a **Sender**, such as a wall button, if you want to link
   it now. For an optional status role, the actuator's feedback object is
   the sender.
4. Check the suggested objects and group addresses in the preview. Choose
   **Add to the change list**, then open **Jobs** to check the affected
   devices.

Open an existing function in its room to change its name, room, assigned
objects, addresses or datapoint types. A room in another address area gives
all its group addresses new values, and the devices need reprogramming. For
an adopted function you can change only the name and the room. Removing a
saved function removes its group addresses and links from the project.

## Apply a template to several rooms

1. Open **Rooms → Templates** and select a room template.
2. In **Apply to rooms**, select the rooms and choose **Preview**.
3. Check the suggested devices, links and conflicts for each room. Choose
   **Adopt** to add the proposed changes to the draft.

## Link two objects directly

1. Enable **Advanced view** in **Project → Settings → View**, then open
   **Rooms → Matrix**.
2. Select the cell where the sender row and receiver column meet.
3. Check the proposed link and group address. To choose a different one,
   enter a free **Custom group address**, such as `1/0/20`.
4. If the preview shows a reserved block, check who it belongs to before
   selecting **Confirm exception**. Choose **Adopt** to add the link to the
   draft.

KNXplain groups addresses by trade, floor or area, then reserves a block
for each function. If a preview reports a conflict or the project changed
since you opened it, resolve the issue and preview again.

The drafts appear in [Jobs](../programming/review-and-run.md). The devices
receive the changes only when you run an approved real job.
