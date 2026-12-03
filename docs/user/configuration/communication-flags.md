# Look up KNX communication flags

[Prepare device changes](README.md)

A communication flag controls what a KNX object does when a value changes
or a telegram arrives. The datapoint type (DPT) describes the value itself,
such as on/off or a temperature.

| Flag (English / German) | What it does |
| --- | --- |
| Communication (C / K) | Enables group communication for the object. The other flags take effect when communication is enabled. |
| Read (R / L) | Answers a request for the current value. |
| Write (W / S) | Accepts a value sent in a write telegram. |
| Transmit (T / Ü) | Sends a write telegram when the object's value changes. |
| Update (U / A) | Accepts a value from a reply to a read request. |
| Read on init (I) | Requests a value after a device reset if the device supports this flag. |

For example, a wall button can **Transmit** an on/off value and the
actuator's switching object can accept it with **Write**. A separate status
object on the actuator can report the resulting state.

[KNX Association flag definitions](https://support.knx.org/hc/en-us/articles/360022048059-Group-Address-panel-detailed)
