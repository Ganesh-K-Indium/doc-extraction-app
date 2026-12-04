"""
The registry of document types: which templates exist (built in, and a workspace's own) and what an upload may ask for. Used by a PDF and a Word file alike,
so a type saved from one kind of file is found when the other is read.
"""
import json
from pathlib import Path
from typing import Any, Dict

from app.services.documents import classify, workspace_types

TEMPLATE_DIR = Path(__file__).resolve().parent.parent.parent / "templates"
AUTO, DISCOVER = "auto", "discover"          # detect the type from the document, or read it as one document with no template


def load_template(name: str) -> Dict[str, Any]:
    """Built-in templates ship with the app; custom ones belong to the workspace in force."""
    f = TEMPLATE_DIR / f"{name}.json"
    if f.is_file():
        return json.loads(f.read_text())
    custom = workspace_types.template(name)
    if custom is not None:
        return custom
    raise FileNotFoundError(f"No template named {name!r}")


def type_templates() -> Dict[str, str]:
    return {d["type"]: d["template"] for d in classify.all_types() if d.get("template")}


def valid_choice(choice: str) -> bool:
    """'auto' (detect), 'discover' (read as one document with no template) or any registered type with a template."""
    return choice in (AUTO, DISCOVER) or choice in type_templates()
