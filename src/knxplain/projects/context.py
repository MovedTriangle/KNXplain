"""The open project: its file and the model built from it. Changes go through here so everything stays in step."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from knxplain.i18n import t
from knxplain.projects.model import ProjectModel
from knxplain.projects.storage import ProjectStore

Raw = dict[str, Any]


class ProjectReadOnly(Exception):
    """The app has no project file to write to, so nothing can be changed."""


class ProjectContext:
    def __init__(self, model: ProjectModel, store: ProjectStore | None = None) -> None:
        self.model = model
        self.store = store
        self._listeners: list[Callable[[ProjectModel], None]] = []

    @property
    def editable(self) -> bool:
        return self.store is not None

    def on_change(self, listener: Callable[[ProjectModel], None]) -> None:
        """Register a function that is called with the new model after every change."""
        self._listeners.append(listener)

    def apply(self, action: str, messages: list[str], new_raw: Raw, meta_update: Raw | None = None) -> ProjectModel:
        """Save the changed project data with a backup and a history entry, then tell everyone about the new model."""
        if self.store is None:
            raise ProjectReadOnly(t("This project is read-only"))
        model = ProjectModel(new_raw)  # build first: a project that cannot be built must never be saved
        self.store.save(action, messages, data=new_raw, meta_update=meta_update)
        self.model = ProjectModel(self.store.data)
        for listener in self._listeners:
            listener(self.model)
        return self.model

    def reload(self, before_notify=None):
        """Reload a recovered multi-file publication without creating another edit."""
        if self.store is None:
            raise ProjectReadOnly(t("This project is read-only"))
        loaded = ProjectStore.open(self.store.path)
        self.store.data = loaded.data
        self.model = ProjectModel(loaded.data)
        if before_notify:
            before_notify(self.model)
        for listener in self._listeners:
            listener(self.model)
        return self.model
