"""Names for fields: a label turned into a key, and keys made unique. The same for a PDF page's fields and a Word document's."""
import re
from typing import Dict, List, Optional


def slug(s: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (s or "").lower()).strip("_")[:48]


def canon(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def unique(keys: List[str]) -> List[str]:
    seen: Dict[str, int] = {}
    out = []
    for k in keys:
        seen[k] = seen.get(k, 0) + 1
        out.append(k if seen[k] == 1 else f"{k}_{seen[k]}")
    return out
