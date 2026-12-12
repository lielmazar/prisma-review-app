"""Build the RSER submission files from the paper doc's Markdown export.

Follows the journal's Guide for Authors (read 12 Dec 2026):
- editable Word, single column, no strikethrough or underline; numbered sections; abstract outside the numbering;
- title page with title, authors, affiliations and the corresponding author's e-mail;
- word count stated under the abstract (excluding title, authors, affiliations, keywords, abbreviations, captions,
  acknowledgements and references; tables and working notes are not counted either);
- highlights as a separate editable file with "highlights" in its name;
- tables as editable text, captioned, numbered, with no vertical rules or shading;
- figures as separate files; captions in the manuscript;
- declarations (CRediT, competing interest, funding, generative AI) before the references; acknowledgements directly
  before the references; numbered references.
Working notes and the "(not read in full)" reading marks are kept in the working doc and left out here.

  python3 build_docx.py paper.md OUTDIR
"""
import re
import sys
from collections import OrderedDict

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

FONT = "Times New Roman"


# ---------------------------------------------------------------- markdown
def unescape(t):
    t = t.replace("&#91;", "[").replace("&#93;", "]").replace("&amp;", "&")
    return re.sub(r"\\([\[\]\*_#|`>~-])", r"\1", t)


def strip_reading_marks(t):
    t = re.sub(r"\s*\(not read in full\)", "", t)
    return t


def runs(text):
    """Inline Markdown → [(text, bold, italic)]. Links become their text."""
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r"\1", text)
    out = []
    for part in re.split(r"(\*\*[^*]+\*\*|(?<![\w*])\*[^*\s][^*]*\*(?![\w*]))", text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            out.append((unescape(part[2:-2]), True, False))
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            out.append((unescape(part[1:-1]), False, True))
        else:
            out.append((unescape(part), False, False))
    return out


def plain(text):
    return "".join(t for t, _, _ in runs(text))


def blocks(md):
    """Markdown → list of (kind, payload)."""
    lines = md.splitlines()
    i, out = 0, []
    while i < len(lines):
        ln = lines[i]
        if not ln.strip():
            i += 1
            continue
        m = re.match(r"^(#{1,3}) (.*)", ln)
        if m:
            out.append(("h" + str(len(m.group(1))), m.group(2).strip()))
            i += 1
            continue
        if ln.startswith("|"):
            rows = []
            while i < len(lines) and lines[i].startswith("|"):
                cells = [c.strip() for c in re.split(r"(?<!\\)\|", lines[i].strip())[1:-1]]
                if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            out.append(("table", rows))
            continue
        if re.match(r"^- ", ln):
            items = []
            while i < len(lines) and re.match(r"^- ", lines[i]):
                items.append(lines[i][2:])
                i += 1
            out.append(("ul", items))
            continue
        if re.match(r"^\d+\. ", ln):
            items = []
            while i < len(lines) and re.match(r"^\d+\. ", lines[i]):
                items.append(re.sub(r"^\d+\. ", "", lines[i]))
                i += 1
            out.append(("ol", items))
            continue
        if ln.startswith(">"):
            buf = []
            while i < len(lines) and lines[i].startswith(">"):
                buf.append(lines[i].lstrip("> ").rstrip())
                i += 1
            out.append(("p", " ".join(b for b in buf if b)))
            continue
        buf = [ln]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#|\||- |\d+\. |>)", lines[i]):
            buf.append(lines[i])
            i += 1
        out.append(("p", " ".join(buf)))
    return out


def sections(bl):
    """Split blocks by level-2 heading: OrderedDict(heading → blocks)."""
    secs, cur = OrderedDict(), "_front"
    secs[cur] = []
    for k, v in bl:
        if k == "h2":
            cur = v
            secs[cur] = []
        else:
            secs[cur].append((k, v))
    return secs


def words(text):
    text = re.sub(r"\[PLACEHOLDER[^\]]*\]", " ", text)
    return len(re.findall(r"[A-Za-z0-9][A-Za-z0-9'’\-–./%]*", text))


# ---------------------------------------------------------------- docx helpers
def base_document():
    d = Document()
    sec = d.sections[0]
    sec.page_height, sec.page_width = Cm(29.7), Cm(21.0)
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, side, Cm(2.5))
    st = d.styles["Normal"]
    st.font.name, st.font.size = FONT, Pt(12)
    st.element.rPr.rFonts.set(qn("w:eastAsia"), FONT)
    pf = st.paragraph_format
    pf.line_spacing, pf.space_after, pf.space_before = 1.5, Pt(6), Pt(0)
    for name, size in (("Heading 1", 12), ("Heading 2", 12), ("Heading 3", 12), ("Title", 14)):
        h = d.styles[name]
        h.font.name, h.font.size, h.font.bold, h.font.italic = FONT, Pt(size), True, name == "Heading 3"
        h.font.color.rgb = None
        h.font.underline = False
        rpr = h.element.get_or_add_rPr()
        fonts = rpr.find(qn("w:rFonts"))
        if fonts is None:
            fonts = OxmlElement("w:rFonts")
            rpr.append(fonts)
        for a in ("w:ascii", "w:hAnsi", "w:eastAsia", "w:cs"):
            fonts.set(qn(a), FONT)
        for a in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            if fonts.get(qn(a)) is not None:
                del fonts.attrib[qn(a)]
        ppr = h.element.get_or_add_pPr()
        for el in ppr.findall(qn("w:pBdr")):
            ppr.remove(el)
        for el in rpr.findall(qn("w:color")):
            rpr.remove(el)
        h.paragraph_format.space_before, h.paragraph_format.space_after = Pt(12), Pt(6)
        h.paragraph_format.line_spacing = 1.5
    return d


def page_numbers_and_lines(d, line_numbers=True):
    sec = d.sections[0]
    p = sec.footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for kind, text in (("begin", None), (None, "PAGE"), ("end", None)):
        r = p.add_run()
        if kind:
            fc = OxmlElement("w:fldChar")
            fc.set(qn("w:fldCharType"), kind)
            r._r.append(fc)
        else:
            it = OxmlElement("w:instrText")
            it.set(qn("xml:space"), "preserve")
            it.text = text
            r._r.append(it)
    if line_numbers:
        ln = OxmlElement("w:lnNumType")
        ln.set(qn("w:countBy"), "1")
        ln.set(qn("w:restart"), "continuous")
        ln.set(qn("w:distance"), "360")
        sec._sectPr.append(ln)


def para(d, text, style=None, bold_all=False, italic_all=False, align=None, size=None):
    p = d.add_paragraph(style=style)
    for t, b, i in runs(text):
        r = p.add_run(t)
        r.bold = b or bold_all or None
        r.italic = i or italic_all or None
        if size:
            r.font.size = Pt(size)
    if align:
        p.alignment = align
    return p


def no_borders_but_rules(table):
    """Horizontal rules only: top of table, under the header row, bottom of table. No vertical rules, no shading."""
    tbl = table._tbl
    tblPr = tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge, val in (("top", "single"), ("left", "nil"), ("bottom", "single"), ("right", "nil"),
                      ("insideH", "nil"), ("insideV", "nil")):
        el = OxmlElement(f"w:{edge}")
        el.set(qn("w:val"), val)
        if val == "single":
            el.set(qn("w:sz"), "8")
            el.set(qn("w:color"), "000000")
        borders.append(el)
    tblPr.append(borders)
    for cell in table.rows[0].cells:
        tcPr = cell._tc.get_or_add_tcPr()
        tcb = OxmlElement("w:tcBorders")
        b = OxmlElement("w:bottom")
        b.set(qn("w:val"), "single")
        b.set(qn("w:sz"), "6")
        b.set(qn("w:color"), "000000")
        tcb.append(b)
        tcPr.append(tcb)


def add_table(d, rows):
    t = d.add_table(rows=len(rows), cols=len(rows[0]))
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for ri, row in enumerate(rows):
        for ci, cell in enumerate(row):
            c = t.cell(ri, ci)
            c.text = ""
            p = c.paragraphs[0]
            p.paragraph_format.line_spacing = 1.0
            p.paragraph_format.space_after = Pt(2)
            for txt, b, it in runs(cell):
                r = p.add_run(txt)
                r.font.size = Pt(10)
                r.bold = (b or ri == 0) or None
                r.italic = it or None
    no_borders_but_rules(t)
    d.add_paragraph()
    return t


def render_blocks(d, bl, counter=None):
    for k, v in bl:
        if k == "h3":
            d.add_heading(plain(v), level=2)
            if counter is not None:
                counter.append(plain(v))
        elif k == "p":
            p = para(d, v)
            if counter is not None and not re.match(r"^\*\*Table \d+\.\*\*", v):
                counter.append(plain(v))
            if re.match(r"^\*\*Table \d+\.\*\*", v):
                p.paragraph_format.keep_with_next = True
        elif k in ("ul", "ol"):
            for it in v:
                para(d, it, style="List Bullet" if k == "ul" else "List Number")
                if counter is not None:
                    counter.append(plain(it))
        elif k == "table":
            add_table(d, v)


# ---------------------------------------------------------------- build
def build(md_path, outdir):
    md = strip_reading_marks(open(md_path, encoding="utf-8").read())
    secs = sections(blocks(md))
    front = OrderedDict((k, v) for k, v in secs.items())

    def field(name):
        for k, v in front["Title page"]:
            if k == "p" and v.startswith(f"**{name}:**"):
                return v.split(":**", 1)[1].strip()
        return ""
    title = plain(field("Title"))
    authors = field("Authors")
    tp = [v for k, v in front["Title page"] if k == "p"]
    affils = [v for v in tp if re.match(r"^[ᵃᵇᶜᵈ] ", v)]
    corresponding = next((v for v in tp if v.startswith("\\*Corresponding") or v.startswith("*Corresponding")), "")
    highlights = next((v for k, v in front["Highlights"] if k == "ul"), [])
    abstract = next(v for k, v in front["Abstract"] if k == "p" and not v.startswith("**"))
    keywords = next(v for k, v in front["Abstract"] if k == "p" and v.startswith("**Keywords:**"))

    body_order = [s for s in secs if re.match(r"^\d+\. ", s)]
    tail = ["CRediT authorship contribution statement", "Declaration of competing interest", "Funding",
            "Declaration of generative AI and AI-assisted technologies in the manuscript preparation process",
            "Data availability", "Acknowledgements"]
    appendices = [s for s in secs if s.startswith("Appendix ")]

    # word count
    count = [plain(abstract)]
    tmp = Document()
    for s in body_order:
        count.append(plain(s))
        render_blocks(tmp, secs[s], count)
    for s in tail[:-1]:
        render_blocks(tmp, secs.get(s, []), count)
    for s in appendices:
        render_blocks(tmp, secs[s], count)
    n_words = sum(words(t) for t in count)

    d = base_document()
    page_numbers_and_lines(d)
    p = d.add_paragraph(style="Title")
    r = p.add_run(title)
    r.font.name, r.font.size, r.bold = FONT, Pt(14), True
    r._r.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)
    para(d, authors)
    for a in affils:
        para(d, a)
    para(d, corresponding)
    d.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    d.add_heading("Abstract", level=1)
    para(d, abstract)
    para(d, f"**Word count:** {n_words:,}")
    para(d, keywords)
    d.add_heading("Abbreviations", level=1)
    render_blocks(d, front["Abbreviations"])
    for s in body_order:
        d.add_heading(plain(s), level=1)
        render_blocks(d, secs[s])
    for s in tail:
        if s in secs:
            d.add_heading(s, level=1)
            render_blocks(d, secs[s])
    d.add_heading("References", level=1)
    for k, v in secs["References"]:
        if k == "p" and not v.startswith("*Working note"):
            q = para(d, v)
            q.paragraph_format.line_spacing = 1.15
    for s in appendices:
        d.add_heading(s, level=1)
        render_blocks(d, secs[s])
    d.add_heading("Figure captions", level=1)
    render_blocks(d, secs["Figure captions"])
    name = f"{outdir}/Manuscript.docx"
    d.save(name)
    fix_fonts(name)

    # highlights
    h = base_document()
    h.add_heading("Highlights", level=1)
    for it in highlights:
        para(h, it, style="List Bullet")
    h.save(f"{outdir}/Highlights.docx")
    fix_fonts(f"{outdir}/Highlights.docx")
    return {"words": n_words, "title": title, "highlights": [plain(x) for x in highlights],
            "highlight_lengths": [len(plain(x)) for x in highlights], "abstract_words": words(plain(abstract)),
            "keywords": plain(keywords), "sections": body_order + tail + ["References"] + appendices + ["Figure captions"]}




def fix_fonts(path):
    """Point every theme font at Times New Roman, so no style falls back to Calibri or Cambria."""
    import shutil, tempfile, zipfile
    tmp = tempfile.mktemp(suffix=".docx")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == "word/theme/theme1.xml":
                t = data.decode()
                t = re.sub(r'(<a:(?:latin|ea|cs) typeface=")[^"]*(")', r"\1" + FONT + r"\2", t)
                data = t.encode()
            elif item.filename == "word/styles.xml":
                t = data.decode()
                t = re.sub(r'\s+w:(?:ascii|hAnsi|eastAsia|cs)Theme="[^"]*"', "", t)
                t = re.sub(r'\s+w:cstheme="[^"]*"', "", t)
                data = t.encode()
            zout.writestr(item, data)
    shutil.move(tmp, path)


if __name__ == "__main__":
    import json
    print(json.dumps(build(sys.argv[1], sys.argv[2]), indent=1, ensure_ascii=False))
