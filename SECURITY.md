# Security Policy

## Supported versions

Only the latest release receives security fixes.

## Report a vulnerability

Do not open a public issue for a vulnerability.
Use [private vulnerability reporting](https://github.com/MovedTriangle/KNXplain/security/advisories/new) on GitHub.

Give this information in your report:

- The KNXplain version or commit.
- The affected component, for example the web API, the bus access, or the project files.
- The steps that reproduce the problem.
- The possible effect, for example an unapproved write to a KNX device.

Do not attach project files, `.knxproj` files, or KNX security keys.

## What happens next

The maintainer replies within 14 days. If the report is valid, the maintainer prepares a fix and
publishes a security advisory. If you agree, the advisory names you.

## Scope

These areas are important:

- A write to a real device without the explicit approval of the user.
- Access to the web app from outside `127.0.0.1` without an explicit configuration.
- Disclosure of KNX security keys, passwords, or project data.

A KNX installation that is open to the internet is not a KNXplain vulnerability.
