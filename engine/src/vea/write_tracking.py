"""Context-local notification before project file mutations."""
from contextvars import ContextVar
from pathlib import Path
from typing import Callable

write_observer: ContextVar[Callable[[Path, bool], None] | None] = ContextVar("write_observer", default=None)


def track_write(path: str | Path, *, created: bool = False) -> None:
    observer = write_observer.get()
    if observer is not None:
        observer(Path(path), created)
