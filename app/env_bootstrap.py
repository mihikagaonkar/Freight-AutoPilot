"""Load repository-root `.env` into `os.environ` before other app code reads env vars."""

from __future__ import annotations

from pathlib import Path


def load_dotenv_file() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    root = Path(__file__).resolve().parent.parent
    path = root / ".env"
    if path.is_file():
        load_dotenv(path, override=False)
