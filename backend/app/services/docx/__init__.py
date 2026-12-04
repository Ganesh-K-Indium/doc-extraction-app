"""
Word documents (.docx), read from their own XML instead of a picture of a page.

A redlined contract is not a scan: every word, who inserted or deleted it, when, and the comment thread beside it is stored
in the file. Reading that directly is exact (there is no OCR, no model, no guessing), so this package does not use the PDF
reading stages. Its output is stored on the same Extraction record, as one JSON result with "kind": "docx".

    ooxml.py      the package (zip) and safe XML parsing
    numbering.py  list labels ("3.2", "(a)", bullets), computed for the final text and again for the original
    body.py       paragraphs, tables and every kind of tracked change, with comment anchors
    comments.py   comment threads (author, date, resolved, replies)
    extract.py    the whole file -> one result, plus the audit that proves nothing was dropped
    compare.py    what changed between two drafts of the same document
"""
