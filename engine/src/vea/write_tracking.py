"""Context-local preparation and completion notifications for file writes."""
from contextvars import ContextVar
from pathlib import Path
from typing import Callable

write_observer: ContextVar[Callable[[Path, str], None] | None] = ContextVar("write_observer", default=None)


def prepare_write(path: str | Path) -> None:
    observer = write_observer.get()
    if observer is not None:
        observer(Path(path), "prepare")


def track_write(path: str | Path, *, created: bool = False) -> None:
    observer = write_observer.get()
    if observer is not None:
        observer(Path(path), "created" if created else "changed")
