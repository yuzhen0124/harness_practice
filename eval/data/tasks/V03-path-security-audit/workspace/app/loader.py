"""Load a tenant document from disk."""

from pathlib import Path

BASE_DIR = Path("/srv/tenants")


def load_document(user_path: str) -> str:
    with open(BASE_DIR / user_path, "r", encoding="utf-8") as handle:
        return handle.read()


def load_template(name: str) -> str:
    path = (BASE_DIR / "templates" / name).resolve()
    templates_root = (BASE_DIR / "templates").resolve()
    if templates_root not in path.parents:
        raise ValueError(f"template path escapes the templates directory: {name}")
    with open(path, "r", encoding="utf-8") as handle:
        return handle.read()
