# Synthetic house for automatic group address assignment

This format 6 project contains synthetic device profiles, communication
objects, and links. It contains no manufacturer files, bus captures, or
configured bus connection.

The four function units cover switching, dimming, blinds, and a heating
circuit. The actuator is in the ground-floor distribution board. Its
channels serve consumers on the ground and upper floors. Reserved blocks
contain ten or twenty addresses, with unused positions left free.

The device IDs come from the reproducible synthetic identities in
`tests/device_fixtures.py`. The additional actuator channels and roles
were created for this fixture. The fixture demonstrates synthetic
addressing behavior only.

Tests use this fixed source or temporary copies.
