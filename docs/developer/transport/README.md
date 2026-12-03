# Transport

This folder describes the layer between application and bus. It includes the bus monitor, APDU and cEMI codecs and the management transport.

Files in reading order:

1. [switch-control.md](switch-control.md): Generic actuator control. Matching switch objects get the buttons On, Off and Read status.
2. [duplicate-handling.md](duplicate-handling.md): Handling of numbered TPDU duplicates within a connection, evidenced against the Transport Layer standard.

Code: `src/knxplain/transport/`. Tests: `tests/transport/`.
