# Contributing to KNXplain

You can report bugs, suggest features, and send pull requests.
All participants follow the [Code of Conduct](CODE_OF_CONDUCT.md).

## Report a bug or suggest a feature

Open an [issue](https://github.com/MovedTriangle/KNXplain/issues). For a bug, give this information:

- The KNXplain version or commit.
- Your operating system and Python version.
- The steps that cause the problem, the result you expected, and the result you got.
- The log output or the error message.

Do not attach project files, `.knxproj` files, or passwords.
They can contain the layout of your home and security keys.

## Safety rule for real devices

KNXplain can write to real KNX devices. A pull request must not remove or weaken an approval step.
A test must never access a real bus. Tests build their data in memory or in a temporary folder and use a simulation.

## Set up a development checkout

[Development](docs/developer/development.md) tells you how to install the dev extras and run the demo.
The [source structure](docs/developer/source-structure.md) tells you which domain package owns which logic.

## Send a pull request

1. Fork the repository and create a branch from `main`.
2. Make one logical change per pull request.
3. Add or change tests for the behavior that you change.
4. Run the tests for the affected area, for example `.venv/bin/python -m pytest -q -n auto`.
5. Run the style check with `.venv/bin/python -m pycodestyle src`. The limit is 120 characters per line.
6. If your change affects users or the source structure, update the documentation under `docs/`.
7. Open the pull request and describe what changed and why.

If you change the project format, the programming flow, or more than one package, also run the full offline run:

```bash
.venv/bin/python -m pytest -q -n auto -m ""
```

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/), for example
`fix(web): the address view reads a missing serial number`.

## License

KNXplain uses the [MIT License](LICENSE). If you send a contribution, you agree that it uses the same license.
