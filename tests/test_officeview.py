import io
import zipfile

import pytest

from tdrive.officeview import OfficeError, office_ext, office_html

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
S = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
PR = 'xmlns="http://schemas.openxmlformats.org/package/2006/relationships"'
A = 'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"'


def _zip(files: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def test_docx_headings_text_and_tables():
    doc = f"""<w:document {W}><w:body>
      <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Course outline</w:t></w:r></w:p>
      <w:p><w:r><w:rPr><w:b/></w:rPr><w:t>Bold</w:t></w:r><w:r><w:t xml:space="preserve"> and &lt;plain&gt;</w:t></w:r></w:p>
      <w:tbl><w:tr><w:tc><w:p><w:r><w:t>Week 1</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>Intro</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
    </w:body></w:document>"""
    html = office_html("notes.docx", _zip({"word/document.xml": doc}))
    assert "<h1>Course outline</h1>" in html
    assert "<b>Bold</b> and &lt;plain&gt;" in html
    assert "<td><p>Week 1</p></td>" in html


def test_xlsx_shared_strings_numbers_and_sheet_names():
    book = f"""<workbook {S} {R}><sheets><sheet name="Marks" sheetId="1" r:id="rId1"/></sheets></workbook>"""
    rels = f"""<Relationships {PR}><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>"""
    strings = f"""<sst {S}><si><t>Name</t></si><si><t>Ama</t></si></sst>"""
    sheet = f"""<worksheet {S}><sheetData>
      <row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="inlineStr"><is><t>Score</t></is></c></row>
      <row r="2"><c r="A2" t="s"><v>1</v></c><c r="B2"><v>87.5</v></c><c r="C2"><v>3</v></c></row>
    </sheetData></worksheet>"""
    data = _zip({"xl/workbook.xml": book, "xl/_rels/workbook.xml.rels": rels,
                 "xl/sharedStrings.xml": strings, "xl/worksheets/sheet1.xml": sheet})
    html = office_html("marks.xlsx", data)
    assert "Marks" in html
    assert "<td>Name</td><td>Score</td>" in html
    assert "<td>Ama</td><td>87.5</td><td>3</td>" in html
    assert "<th>C</th>" in html


def test_pptx_slides_in_order():
    slide = lambda t: f"""<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" {A}>
      <a:p><a:r><a:t>{t}</a:t></a:r></a:p></p:sld>"""
    data = _zip({"ppt/slides/slide10.xml": slide("Last"), "ppt/slides/slide2.xml": slide("Second"),
                 "ppt/slides/slide1.xml": slide("First")})
    html = office_html("deck.pptx", data)
    assert html.index("First") < html.index("Second") < html.index("Last")


def test_unsupported_and_damaged_files():
    assert office_ext("old.doc") == ""
    assert office_ext("Sheet.XLSX") == "xlsx"
    with pytest.raises(OfficeError):
        office_html("broken.docx", b"not a zip")
