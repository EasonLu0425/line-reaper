"""Repository Protocol -- typing-only interface, no logic."""

from __future__ import annotations

from typing import Any, Protocol


class Repository(Protocol):
    def find_by_id(self, conn: Any, id_: Any) -> Any: ...

    def create(self, conn: Any, **kwargs: Any) -> Any: ...
