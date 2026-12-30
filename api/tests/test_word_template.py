"""Fill in a template: every kind of blank a Word file can hold, found and filled.

The templates are made here, piece by piece, as Word writes them.
"""
import io
import re

import pytest
from docx import Document
from docx.enum.text import WD_COLOR_INDEX
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn

from api.services import word_template as wt

NS = nsdecls("w") + ' xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"' \
    ' xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"' \
    ' xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" xmlns:v="urn:schemas-microsoft-com:vml"'


def saved(document) -> bytes:
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def words(data: bytes) -> str:
    document = Document(io.BytesIO(data))
    return "\n".join(wt._words(root) for root in wt._roots(document))


def xml(document, inner: str):
    document.element.body.insert(len(document.element.body) - 1, parse_xml(f"<w:p {NS}>{inner}</w:p>"))


def labels(data: bytes):
    return [(b.label, b.kind) for b in wt.read(data).blanks]


def test_marks_of_every_kind_even_cut_across_runs():
    d = Document()
    d.add_paragraph("Between {{client_name}} and [Supplier name], on <Start date>.")
    p = d.add_paragraph("Site: ")
    for piece in ("{{cli", "ent_", "name}}"):          # Word cuts words anywhere
        p.add_run(piece).bold = True
    d.add_paragraph("Rate: $____ an hour, for ${hours} hours, at «Address» until __/__/____ or [●].")
    d.add_paragraph("See [1], [sic] and write to <someone@example.com>.")
    lit = d.add_paragraph("The unit is a ")
    lit.add_run("Model name").font.highlight_color = WD_COLOR_INDEX.YELLOW
    data = saved(d)
    found = wt.read(data)
    assert [b.label for b in found.blanks] == [
        "client name", "Supplier name", "Start date", "Rate: $", "hours", "Address", "until", "or", "Model name"]
    assert len(found.blanks) == 9 and len(found.blanks[0].spots) == 2
    out = wt.fill(data, {1: "Acme Ltd", 2: "Pumps & Co", 3: "1 May 2026", 4: "95", 5: "40", 6: "1 Main St", 7: "31/12/2026", 8: "earlier", 9: "P-200"})
    text = words(out)
    assert "Between Acme Ltd and Pumps & Co, on 1 May 2026." in text and "Site: Acme Ltd" in text
    assert "Rate: $95 an hour, for 40 hours, at 1 Main St until 31/12/2026 or earlier." in text
    assert "See [1], [sic] and write to <someone@example.com>." in text and "The unit is a P-200" in text
    filled = Document(io.BytesIO(out))
    bold = [r.text for r in filled.paragraphs[1].runs if r.bold]
    assert bold == ["Acme Ltd"]                        # the blank's own look is kept
    assert not any(r.font.highlight_color for q in filled.paragraphs for r in q.runs)


def test_what_nobody_could_fill_stays_and_is_lit():
    d = Document()
    d.add_paragraph("Prepared for {{client}} by the {{team}} team.")
    d.add_paragraph("Serial number:")
    data = saved(d)
    out = Document(io.BytesIO(wt.fill(data, {1: "Acme"})))
    first, second = out.paragraphs
    assert first.text == "Prepared for Acme by the {{team}} team."
    assert [r.text for r in first.runs if r.font.highlight_color == WD_COLOR_INDEX.YELLOW] == ["{{team}}"]
    assert second.text == "Serial number: ____" and second.runs[-1].font.highlight_color == WD_COLOR_INDEX.YELLOW


def control(about: str, content: str) -> str:
    return f"<w:sdt><w:sdtPr>{about}</w:sdtPr><w:sdtContent>{content}</w:sdtContent></w:sdt>"


GREY = '<w:r><w:rPr><w:rStyle w:val="PlaceholderText"/></w:rPr><w:t>Click to enter text.</w:t></w:r>'


def test_words_own_controls():
    d = Document()
    xml(d, "<w:r><w:t xml:space='preserve'>Owner: </w:t></w:r>" + control(
        '<w:alias w:val="Owner"/><w:showingPlcHdr/><w:dataBinding w:xpath="/a" w:storeItemID="{1}"/><w:text/>', GREY))
    xml(d, "<w:r><w:t xml:space='preserve'>Risk: </w:t></w:r>" + control(
        '<w:showingPlcHdr/><w:dropDownList><w:listItem w:value="">'"</w:listItem>"
        '<w:listItem w:displayText="Low" w:value="1"/><w:listItem w:displayText="High" w:value="2"/></w:dropDownList>', GREY))
    xml(d, control('<w:alias w:val="Country"/><w:text/>', "<w:r><w:t>Canada</w:t></w:r>"))      # answered already
    xml(d, "".join(control(f'<w14:checkbox><w14:checked w14:val="0"/><w14:checkedState w14:val="2612" w14:font="MS Gothic"/></w14:checkbox>',
                           "<w:r><w:t>☐</w:t></w:r>") + f"<w:r><w:t xml:space='preserve'> {o}  </w:t></w:r>" for o in ("Gas", "Electric")))
    data = saved(d)
    found = wt.read(data).blanks
    assert [(b.label, b.kind, b.options) for b in found[:2]] == [("Owner", "text", []), ("Risk", "choice", ["Low", "High"])]
    assert found[2].kind == "choice" and found[2].options == ["Gas", "Electric"] and len(found) == 3
    out = wt.fill(data, {1: "Ada", 2: "high", 3: "Electric"})
    assert "Owner: Ada" in words(out) and "Risk: High" in words(out) and "☐ Gas ☒ Electric" in words(out)
    raw = Document(io.BytesIO(out)).element.xml
    assert "dataBinding" not in raw and "PlaceholderText" not in raw
    # A list takes only what is on it.
    assert "Medium" not in words(wt.fill(data, {2: "Medium"}))


def test_old_form_fields_and_mail_merge():
    def form(data, result=""):
        return (f'<w:r><w:fldChar w:fldCharType="begin"><w:ffData>{data}</w:ffData></w:fldChar></w:r><w:r><w:instrText> FORMTEXT </w:instrText></w:r>'
                f'<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>{result}</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r>')
    d = Document()
    xml(d, "<w:r><w:t xml:space='preserve'>Patient: </w:t></w:r>" + form('<w:name w:val="Text1"/><w:textInput/>', "     "))
    xml(d, "<w:r><w:t xml:space='preserve'>Shift: </w:t></w:r>" + form(
        '<w:name w:val="Dropdown1"/><w:ddList><w:listEntry w:val="Day"/><w:listEntry w:val="Night"/></w:ddList>'))
    xml(d, form('<w:name w:val="Check1"/><w:checkBox><w:sizeAuto/><w:default w:val="0"/></w:checkBox>') + "<w:r><w:t xml:space='preserve'> Urgent </w:t></w:r>")
    xml(d, "<w:r><w:t xml:space='preserve'>Dear </w:t></w:r><w:r><w:fldChar w:fldCharType='begin'/></w:r><w:r><w:instrText> MERGEFIELD First_Name </w:instrText></w:r>"
           "<w:r><w:fldChar w:fldCharType='separate'/></w:r><w:r><w:t>«First_Name»</w:t></w:r><w:r><w:fldChar w:fldCharType='end'/></w:r><w:r><w:t>,</w:t></w:r>")
    xml(d, "<w:r><w:t xml:space='preserve'>Page </w:t></w:r><w:r><w:fldChar w:fldCharType='begin'/></w:r><w:r><w:instrText> PAGE </w:instrText></w:r>"
           "<w:r><w:fldChar w:fldCharType='separate'/></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType='end'/></w:r>")
    data = saved(d)
    found = wt.read(data).blanks
    assert [(b.label, b.kind) for b in found] == [("Patient", "text"), ("Shift", "choice"), ("Urgent", "choice"), ("First Name", "text")]
    out = wt.fill(data, {1: "Jo", 2: "Night", 3: "Yes", 4: "Ana"})
    raw = Document(io.BytesIO(out)).element.xml
    assert "Patient: Jo" in words(out) and "Dear Ana," in words(out) and "MERGEFIELD" not in raw and "PAGE" in raw
    assert '<w:result w:val="1"/>' in raw and "<w:checked/>" in raw


def test_tick_boxes_in_a_line_down_a_list_and_answered():
    d = Document()
    d.add_paragraph("Is it safe to run? ☐ Yes  ☐ No  ☐ Not checked")
    d.add_paragraph("What was replaced:")
    for part in ("Seal", "Filter", "Belt"):
        d.add_paragraph(f"[ ] {part}")
    d.add_paragraph("Approved: ☒ Yes ☐ No")
    data = saved(d)
    found = wt.read(data).blanks
    assert [(b.label, b.options, b.many) for b in found] == [
        ("Is it safe to run?", ["Yes", "No", "Not checked"], False), ("What was replaced", ["Seal", "Filter", "Belt"], True)]
    text = words(wt.fill(data, {1: "No", 2: "Seal; Belt"}))
    assert "☐ Yes ☒ No ☐ Not checked" in text and "[x] Seal" in text and "[ ] Filter" in text and "[x] Belt" in text
    assert "Approved: ☒ Yes ☐ No" in text


def grid(d, rows):
    t = d.add_table(rows=len(rows), cols=len(rows[0]))
    for r, row in enumerate(rows):
        for c, said in enumerate(row):
            t.cell(r, c).text = said
    return t


def test_tables():
    d = Document()
    grid(d, [["Client", "", "Order number", ""], ["Address:", "", "", ""]])
    d.add_paragraph("Parts used")
    grid(d, [["Part", "Quantity", "Price"], ["", "", ""], ["", "", ""]])
    d.add_paragraph("Checks")
    grid(d, [["Check", "Yes", "No", "N/A"], ["Guards fitted", "", "", ""], ["Leaks", "", "", ""]])
    d.add_paragraph("Readings")
    grid(d, [["", "Before", "After"], ["Pressure", "", ""]])
    data = saved(d)
    found = wt.read(data)
    kinds = {b.label: b.kind for b in found.blanks}
    assert kinds["Client"] == kinds["Order number"] == kinds["Address"] == "text"
    assert kinds["Parts used"] == "rows" and kinds["Guards fitted"] == kinds["Leaks"] == "choice"
    assert kinds["Pressure, Before"] == kinds["Pressure, After"] == "text" and len(found.blanks) == 8
    by = {b.label: b.number for b in found.blanks}
    out = Document(io.BytesIO(wt.fill(data, {
        by["Client"]: "Acme", by["Order number"]: "A-17", by["Address"]: "1 Main St",
        by["Parts used"]: [["Seal", "1", "$4"], ["Belt", "2", "$9"], ["Bolt", "8", "$1"]],
        by["Guards fitted"]: "Yes", by["Leaks"]: "No", by["Pressure, Before"]: "2 bar", by["Pressure, After"]: "4 bar"})))
    read = [[[c.text for c in r.cells] for r in t.rows] for t in out.tables]
    assert read[0] == [["Client", "Acme", "Order number", "A-17"], ["Address:", "1 Main St", "", ""]]
    assert read[1][1:] == [["Seal", "1", "$4"], ["Belt", "2", "$9"], ["Bolt", "8", "$1"]]      # a row was added
    assert read[2][1:] == [["Guards fitted", "X", "", ""], ["Leaks", "", "X", ""]]
    assert read[3][1] == ["Pressure", "2 bar", "4 bar"]


def test_merged_cells_and_spacers_are_not_blanks():
    d = Document()
    t = grid(d, [["Section", "Item", "Finding"], ["Pump", "Seal", ""], ["", "Belt", ""]])
    t.cell(1, 0).merge(t.cell(2, 0))
    grid(d, [["", "Acme Pumps Ltd"], ["", "1 Main Street"]])       # a letterhead laid out as a table
    found = wt.read(saved(d)).blanks
    assert len(found) == 2 and all("Finding" in b.label for b in found)


def test_sections_and_labels():
    d = Document()
    d.add_heading("Report", 1)
    d.add_heading("Summary", 2)
    d.add_paragraph("")
    d.add_heading("Scope", 2)
    d.add_paragraph("All pumps on site.")
    d.add_heading("Next steps", 2)
    d.add_paragraph("Prepared by:")
    d.add_paragraph("The rules are:")
    d.add_paragraph("No smoking anywhere.")
    data = saved(d)
    assert labels(data) == [("Summary", "section"), ("Prepared by", "text")]
    out = Document(io.BytesIO(wt.fill(data, {1: "Two pumps failed.\n- Seal worn\n- Belt loose\n1. Order parts", 2: "Ada"})))
    said = [(p.style.name, p.text) for p in out.paragraphs]
    assert said[2:6] == [("Normal", "Two pumps failed."), ("List Bullet", "Seal worn"), ("List Bullet", "Belt loose"), ("List Number", "Order parts")]
    assert ("Normal", "Prepared by: Ada") in said


def test_headers_footers_and_text_boxes():
    d = Document()
    d.sections[0].header.paragraphs[0].text = "{{company}} confidential"
    d.sections[0].footer.paragraphs[0].text = "Version [Version number]"
    box = "<w:txbxContent><w:p><w:r><w:t>Job {{job}}</w:t></w:r></w:p></w:txbxContent>"
    xml(d, f"<w:r><mc:AlternateContent><mc:Choice Requires='wps'><w:drawing><wps:txbx>{box}</wps:txbx></w:drawing></mc:Choice>"
           f"<mc:Fallback><w:pict><v:shape><v:textbox>{box}</v:textbox></v:shape></w:pict></mc:Fallback></mc:AlternateContent></w:r>")
    d.add_paragraph("For {{company}}.")
    data = saved(d)
    found = {b.label: b for b in wt.read(data).blanks}
    assert set(found) == {"job", "company", "Version number"} and len(found["job"].spots) == len(found["company"].spots) == 2
    text = words(wt.fill(data, {found["job"].number: "J-9", found["company"].number: "Acme", found["Version number"].number: "3"}))
    assert text.count("Job J-9") == 2 and "For Acme." in text and "Acme confidential" in text and "Version 3" in text


def test_nobody_signs_for_a_person():
    d = Document()
    d.add_paragraph("Signature: ________   Date: ________")
    grid(d, [["Signed by", "", "Date", ""]])
    d.add_paragraph("Unterschrift: ______")
    d.add_paragraph("Start date: ______")
    data = saved(d)
    found = wt.read(data).blanks
    assert [b.signature for b in found] == [True, True, True, True, True, False]
    assert words(wt.fill(data, {b.number: "Ada" for b in found[:5]})) == words(data)


def test_a_draft_reads_back_as_it_was_corrected():
    d = Document()
    d.add_paragraph("For {{client}}.")
    d.add_paragraph("Parts")
    grid(d, [["Part", "Price"], ["", ""]])
    data = saved(d)
    client, parts = wt.read(data).blanks
    draft = "# Quote\n\n## Filled in\n\n" + wt.entry(client, "Acme", 'contract.pdf, page 2: "Acme"') + "\n" + wt.entry(parts, [["Seal", "$4"]], "list.xlsx") + "\n## Notes\n\nNothing."
    assert wt.values(draft) == {1: "Acme", 2: [["Seal", "$4"]]}
    out = words(wt.from_draft(data, draft.replace("\nAcme\n", "\nBolt & Co\n").replace("| Seal | $4 |", "| Seal | $4 |\n| Belt | $9 |")))
    assert "For Bolt & Co." in out and "Belt $9" in out
    assert wt.values(wt.entry(client, "")) == {}


def test_not_a_word_file_and_no_blanks():
    with pytest.raises(wt.NotWord):
        wt.read(b"hello")
    d = Document()
    d.add_paragraph("Nothing to fill in here: just words. See section 4.")
    assert wt.read(saved(d)).blanks == []
