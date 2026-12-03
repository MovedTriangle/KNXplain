# Review your first change offline

[User documentation](../README.md)

Use the Demohaus project to try a prepared change to a motion detector.
You will check what will change and see the result of a virtual review.
You can do this without a KNX gateway.

## Open Demohaus

Use a local KNXplain checkout with Python 3.12 or newer. From the KNXplain
folder, run the following if you haven't set up KNXplain yet.

```sh
python3 -m venv .venv
.venv/bin/pip install -e .
```

Start the demo from the same folder.

```sh
.venv/bin/python scripts/verification/serve_showcase.py --no-telegrams
```

Open the address printed in the terminal, usually
[http://127.0.0.1:8472/](http://127.0.0.1:8472/). Demohaus opens in **Rooms**.

## Find the change and try it

1. In the room tree, open **Demohaus → Einfamilienhaus → Ergeschoss → Flur**.
   Find **EG Bewegungsmelder Flur (1.1.10)** under **Devices**.
2. Under **Open changes**, choose **Go to jobs**. Find the motion
   detector's parameter change and expand **1 device**. Under
   **Brightness**, **Correction Lux value** goes from `127` to `64`.
3. Select that change, keep **Review virtually only** selected and choose
   **Check**. The **Overall review** lists the motion detector and its
   proposed change.
4. Confirm the review and choose **Start virtual review**. Wait for
   **All devices are done** and check that the motion detector's virtual
   review succeeded.

Press **Ctrl+C** in the terminal to stop the demo. To use the same flow
with your own project, [prepare a parameter change](../configuration/guide.md).
