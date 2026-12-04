"""
The demarcation between the kinds of file, kept true: what only a PDF needs lives under services/pdf, what only a Word file needs under services/docx, and what
both use in services/common, documents and quality. Nothing in the shared layers may reach into one kind, and the two kinds never reach into each other.
A failure here names the import that crosses the line.
"""
import ast
import pathlib

APP = pathlib.Path(__file__).resolve().parent.parent / "app"

PDF, DOCX = "app.services.pdf", "app.services.docx"
SHARED = ("app.services.common", "app.services.documents", "app.services.quality")
# (who, may not import): the first is a package prefix or a module, the others are package prefixes
RULES = [
    (PDF, (DOCX, "app.api")),
    (DOCX, (PDF, "app.api")),
    ("app.services.common", (PDF, DOCX, "app.services.documents", "app.services.quality", "app.api")),
    ("app.services.documents", (PDF, DOCX, "app.api")),
    ("app.services.quality", (PDF, DOCX, "app.api")),
    ("app.api.extractions_pdf", (DOCX,)),
    ("app.api.extractions_docx", (PDF,)),
]


def _modules():
    for p in APP.rglob("*.py"):
        name = ".".join(("app",) + p.relative_to(APP).with_suffix("").parts)
        yield (name[: -len(".__init__")] if name.endswith(".__init__") else name), p


def _imports(path: pathlib.Path):
    for n in ast.walk(ast.parse(path.read_text())):
        if isinstance(n, ast.ImportFrom) and n.module and n.module.startswith("app"):
            yield n.module
            for a in n.names:
                yield f"{n.module}.{a.name}"
        elif isinstance(n, ast.Import):
            for a in n.names:
                if a.name.startswith("app"):
                    yield a.name


def _under(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(prefix + ".")


def test_no_module_reaches_across_the_line():
    crossings = []
    for name, path in _modules():
        for who, banned in RULES:
            if not _under(name, who):
                continue
            for imp in set(_imports(path)):
                if any(_under(imp, b) for b in banned):
                    crossings.append(f"{name} imports {imp}")
    assert not crossings, "These imports cross the line between PDF, Word and the shared layers:\n  " + "\n  ".join(sorted(crossings))


def test_the_layout_is_as_documented():
    for folder in ("pdf", "docx", "common", "documents", "quality"):
        assert (APP / "services" / folder / "__init__.py").is_file(), f"services/{folder} is missing"
    for old in ("pipeline.py", "reading", "extraction"):
        assert not (APP / "services" / old).exists(), f"services/{old} should live under services/pdf now"
