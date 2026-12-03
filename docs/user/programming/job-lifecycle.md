# What happens during a job

[Review and run jobs](review-and-run.md)

A draft records a change you want to make. When you choose **Check** in
**Jobs**, KNXplain uses the draft and the saved device reading to prepare a
review. Check it again if you change the selection, edit the draft or
KNXplain tells you the review has expired.

## Virtual review

KNXplain starts with a local model based on the saved reading. It applies
the proposed changes to the model and checks the result. A successful
virtual review tells you what worked on that model. The real device and
its saved reading stay as they were, and the draft remains open.

## Real programming

With your explicit approval of the reviewed job, KNXplain checks the
device and connection, programs the device, then reads it back.
It saves the verified state in the project and clears changes that the
device now has.

When you review more than one device, the review shows each device and
its changes. If a device fails, the rest of the selection waits for a new
review. If the connection drops, start by checking the interrupted job's
status. [Resolve an interrupted job](review-and-run.md#resolve-an-interrupted-job)
