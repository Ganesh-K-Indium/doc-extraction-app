"""
Two small readers of one line of text, for every kind of file: check boxes drawn as symbols ("☒ Option", "Yes ☒ No ☐") and "Label: value" lines.
A PDF page's rows and a Word document's paragraphs are read by the same rules, so a form is read the same way whichever way it arrived.
"""
import re
from typing import Any, Dict, List, Optional, Tuple

LABEL = re.compile(r"^\s*([A-Z#][^:|]{0,48}?)\s*:\s*(.*)$")
CHECKED, EMPTY = "☑☒✔✓■", "☐□"
GLYPH = re.compile("([" + re.escape(CHECKED + EMPTY) + "])")


def box_items(text: str) -> List[Dict[str, Any]]:
    """Check boxes in one line of text: "☒ Option text", or "Option ☒ Other option ☐", or "... days. Yes ☒ No ☐"."""
    parts = GLYPH.split(text.replace(" | ", "  "))
    if len(parts) < 3:
        return []
    items: List[Dict[str, Any]] = []
    before = parts[0].strip()
    labels_after = [p.strip() for p in parts[2::2]]
    if before and before.endswith((":", "?")) and labels_after and all(labels_after):
        # "Flu Vaccine: o Yes o No": a question, then each box with its own option; the question names the group
        tail = re.compile(r"\s+(?:[Ii]f\b.*|[A-Z][A-Za-z ]{1,20}:.*)$")          # what follows the last option ("... If yes, when?", "... Dose:") is a blank of its own
        return [{"label": tail.sub("", parts[i + 1].strip()) or parts[i + 1].strip(), "checked": parts[i] in CHECKED, "group": before.rstrip(":").strip()}
                for i in range(1, len(parts), 2)]
    if not before:                                           # the box comes first: the option's text follows it
        for i in range(1, len(parts), 2):
            label = parts[i + 1].strip() if i + 1 < len(parts) else ""
            if label:
                items.append({"label": label, "checked": parts[i] in CHECKED})
        return items
    for i in range(1, len(parts), 2):                        # the option's text comes first: it ends at the box
        raw = parts[i - 1].strip()
        if i == 1:
            sentences = re.split(r"(?<=[.:;?!])\s+", raw)
            raw = sentences[-1] if sentences else raw                  # "Yes" in "...the past 90 days. Yes"; a long sentence stays whole
            if len(raw) > 140:
                raw = raw[:137].rsplit(" ", 1)[0] + "..."
        if raw:
            items.append({"label": raw, "checked": parts[i] in CHECKED})
    return items


def label_value(text: str) -> Optional[Tuple[str, str]]:
    m = LABEL.match(text)
    if not m:
        return None
    label, value = m.group(1).strip(" *"), m.group(2).strip()
    if len(label.split()) > 7 or value.startswith("//") or not re.search(r"[A-Za-z]", label):
        return None
    return label, value
