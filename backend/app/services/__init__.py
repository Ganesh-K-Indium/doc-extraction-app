"""
Document processing. Three areas, and one rule: pdf/ and docx/ never import each other, and neither knows how the other works.

    pdf/        everything only a PDF needs: pipeline (one upload end to end), reading/ (PDF to page text: pdf_pages, tess, ocr, router, locate,
                table_extractor), extraction/ (page text to values: form_extractor, discover, digital, figures, structure, kv, remainder, checkboxes,
                adjudicate), blank_form (a template drafted from a blank form)
    docx/       everything only a Word file needs: ooxml, body, numbering, comments, views, forms, images, outputs, extract, compare, reports
    common/     what both use, with no knowledge of either: normalize, labels, keys, entities, boxes, vision (a picture read by a model)
    documents/  what a document is, for both: classify, registry (the document types), template_draft, suggest, workspace_types
    quality/    validation (per-document rules), cross (consistency across documents), healthcare
    export.py, usage_tracker.py   the downloadable JSON for either kind, and token use

How scanned pages are read, and by which engine or model, lives in app/engines. tests/test_boundaries.py keeps this map true.
"""
