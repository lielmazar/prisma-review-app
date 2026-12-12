# RSER submission files

Built from the paper doc's Markdown export, laid out to the journal's Guide for Authors.

    python3 build_docx.py paper.md OUT      # Manuscript.docx (word count recomputed) and Highlights.docx
    python3 letters.py                      # Cover letter.docx and Declaration of competing interest.docx (run from this folder; writes to ..)
    node figures.js                         # figures.pptx -> LibreOffice PDF -> pdfseparate -> Figure_1.pdf, Figure_2.pdf

Figure_3.png is a crop of the screening view (1960 x 1090 px, 300 dpi).
