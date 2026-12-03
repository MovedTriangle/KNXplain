# Synthetic mask reader vectors

`application.xml` is a hand-written test application with an 8-bit parameter.
Tests edit a parsed working copy and read the value `42` rather than the
default `0`.

`tests/devices/test_additional_mask_readers.py` defines the expected response
bytes, addresses, and properties as literals, independently of the production
schemas. The sources are KNX Resources 03.05.01 (byte and property tables,
§4.7 cEMI server, §5 coupler filters), BCUs 09.04.01 (§3.1.10.2.1.2 System
State and page 1 pointers), and the individual mask resources in the pinned
ETS 6 `knx_master.xml`. The corresponding `mask_*.py` modules record the
source and hash of each definition.

The IoT tests check the JSON representation of an explicitly bound CoAP
transport using the paths in Falcon's `IoTResources.cs`. Following
`IoTPointConfiguration.ReadGroupObjectTableAsync`, they read CoRE Link
collections first and their individual JSON resources afterward. The tests
exercise local read responses only. Endpoint reachability, OSCORE, and real
hardware fall outside their scope. The test peers open no network connection
and preserve the historical fixtures.
