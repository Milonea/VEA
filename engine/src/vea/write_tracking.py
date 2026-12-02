"""Register intended write paths before mutation for state-based recovery."""
from contextvars import ContextVar
from pathlib import Path
from typing import Callable

write_observer: ContextVar[Callable[[Path], None] | None] = ContextVar("write_observer", default=None)


def prepare_write(path: str | Path) -> None:
    observer = write_observer.get()
    if observer is not None:
        observer(Path(path))
