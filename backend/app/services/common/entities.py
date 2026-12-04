"""
The dates, amounts, percentages, phone numbers, emails and links found in text. One list for every kind of file: a PDF page's blocks, a Word
document's paragraphs and the comparison of two drafts all use the same patterns, so a value is recognised the same way everywhere.
"""
import re
from typing import List, Tuple

ENTITIES: List[Tuple[str, "re.Pattern[str]"]] = [    ("email", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("url", re.compile(r"\bhttps?://\S+|\bwww\.\S+", re.I)),
    ("date", re.compile(r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.? \d{1,2},? \d{4}\b|\b\d{4}-\d{2}-\d{2}\b", re.I)),
    ("amount", re.compile(r"[$€£]\s?\d[\d,]*(?:\.\d{1,2})?|\b\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?\b")),
    ("percent", re.compile(r"\b\d+(?:\.\d+)?\s?%")),
    ("phone", re.compile(r"(?<!\d)\(?\d{3}\)?[\s.\-]\d{3}[\s.\-]\d{4}(?!\d)")),
]
