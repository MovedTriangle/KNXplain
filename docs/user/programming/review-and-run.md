# Review and run jobs

[User documentation](../README.md)

Open **Jobs** after you [prepare a parameter change](../configuration/guide.md)
or [plan a link](../configuration/link-functions.md). KNXplain includes
all open changes for each selected device. A shared change can bring
additional devices into the review.

## Review a selection virtually

1. In **Jobs**, expand the device count next to each change to see the
   affected devices and the before and after values. Select the changes
   you want to review.
2. Keep **Review virtually only** selected and choose **Check**. In
   **Overall review**, check the devices, proposed changes and any items
   KNXplain excluded. If you change the draft or selection, check it again.
3. Confirm the review and choose **Start virtual review**. Check the result
   for each device in **Jobs**. You can reload the page while the review runs.

A successful virtual review leaves the draft ready for a real review.
For a supported partial virtual review, open the device's job details and
choose **Scope** under **For experts** before checking.

## Program the selected devices

Check that the KNX/IP gateway is connected to the intended installation.
KNXplain requires a supported device and a recent reading for real
programming.

1. Select the changes in **Jobs**, clear **Review virtually only** and choose
   **Check**. KNXplain may read devices again to update their readings.
2. In **Overall review**, check the identity, changes and scope for every
   included device. Read the reasons for any excluded devices.
3. With explicit approval for that exact review, confirm the selection
   and choose **Program … now**. KNXplain programs the devices in order
   and stops at the first error.
4. Check the result for each device. A completed real job means KNXplain
   read back the programmed state and saved it in the project.

## Resolve an interrupted job

If a job times out or the connection drops, open the affected device's
job details and check its status before trying again. If the device state
is uncertain, verify the connection and the target device, then choose
**Clarify state by reading** when available. It checks the device without
programming or restarting it.

Once you know the result, review the changes still open in **Jobs**. Any
further real run needs a fresh review and explicit approval.
