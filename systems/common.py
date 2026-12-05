import os
import sqlite3
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TODAY = "2026-12-05"


def demo_today() -> date:
    return date.fromisoformat(os.environ.get("DEMO_TODAY", DEFAULT_TODAY))


def data_dir() -> Path:
    return Path(os.environ.get("EXITGUARD_DATA_DIR", ROOT / "data"))


def database_path(name: str) -> Path:
    return Path(os.environ.get(f"{name.upper()}_DB_PATH", data_dir() / f"{name}.db"))


@contextmanager
def connect(path: Path, *, create: bool = False):
    if create:
        path.parent.mkdir(parents=True, exist_ok=True)
    elif not path.is_file():
        raise FileNotFoundError(f"Seed the demo database first: {path}")
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.row_factory = sqlite3.Row
        yield connection
