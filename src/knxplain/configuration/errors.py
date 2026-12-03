"""Configuration acquisition failures with optional diagnostic evidence."""


class ConfigurationReadError(ValueError):
    def __init__(self, message: str, snapshot: dict | None = None, *, details: dict | None = None):
        super().__init__(message)
        self.snapshot = snapshot
        self.details = details
