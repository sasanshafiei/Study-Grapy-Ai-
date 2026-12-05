"""PowerPoint (.pptx) uploads: acceptance checks, slide-by-slide extraction and "Slide n" citation labels.

The extractor functions run in-process here (no database, any platform); the subprocess path and the upload
-> parse -> sections path need Linux process controls and the disposable database (test container).
"""

from __future__ import annotations

import importlib.util
import io
import os
import sys
import uuid
import zipfile
from pathlib import Path

import pytest

from app.chat.verify import public_locator
from app.errors import ApiError
from app.exams.validation import locator_label
from app.ingestion import extraction
from app.ingestion.extraction import ExtractionFailed, ExtractionLimits, extract_pdf
from app.uploads import PDF_MEDIA_TYPE, PPTX_MEDIA_TYPE, check_declared_type, copy_and_inspect

linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="needs Linux process controls")
CHILD = Path(extraction.__file__).with_name("extract_child.py")
LIMITS = ExtractionLimits(max_pages=50, max_text_chars=100_000, timeout_seconds=30, memory_bytes=512 * 1024 * 1024)

P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
SLIDE = f"{R}/slide"


def _child():
    spec = importlib.util.spec_from_file_location("extract_child_under_test", CHILD)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _slide(*paragraphs: str, hidden: bool = False, extra: str = "") -> str:
    body = "".join(
        "<a:p>" + "<a:br/>".join(f"<a:r><a:t>{line}</a:t></a:r>" for line in p.split("\n")) + "</a:p>" for p in paragraphs
    )
    show = ' show="0"' if hidden else ""
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><p:sld xmlns:p="{P}" xmlns:a="{A}"{show}>'
            f"<p:cSld><p:spTree><p:sp><p:txBody>{body}</p:txBody></p:sp>{extra}</p:spTree></p:cSld></p:sld>")


def make_pptx(slides: list[str], *, order: list[int] | None = None, parts: dict[str, str] | None = None) -> bytes:
    """A minimal package: slides[i] is stored as ppt/slides/slide{i+1}.xml; `order` lists them as shown."""
    order = order or list(range(1, len(slides) + 1))
    ids = "".join(f'<p:sldId id="{255 + n}" r:id="rId{n}"/>' for n in order)
    rels = "".join(f'<Relationship Id="rId{n}" Type="{SLIDE}" Target="slides/slide{n}.xml"/>' for n in order)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types/>')
        archive.writestr("ppt/presentation.xml", f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst>{ids}'
                                                 "</p:sldIdLst></p:presentation>")  # fmt: skip
        archive.writestr("ppt/_rels/presentation.xml.rels",
                         f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}'
                         "</Relationships>")  # fmt: skip
        for number, xml in enumerate(slides, start=1):
            archive.writestr(f"ppt/slides/slide{number}.xml", xml)
        for name, xml in (parts or {}).items():
            archive.writestr(name, xml)
    return buffer.getvalue()


def _extract(child, data: bytes, tmp_path, max_pages=50, max_chars=100_000) -> dict:
    path = tmp_path / f"{uuid.uuid4().hex}.pptx"
    path.write_bytes(data)
    fd = os.open(path, os.O_RDONLY)
    assert child._is_zip(fd)
    return child._extract_pptx(fd, max_pages, max_chars)  # closes fd


def _refused(child, data: bytes, tmp_path, **limits) -> str:
    with pytest.raises(child.Classified) as caught:
        _extract(child, data, tmp_path, **limits)
    return caught.value.code


# --- extraction ------------------------------------------------------------------------------------------------


def test_slides_are_read_in_presentation_order_with_slide_numbers(tmp_path):
    child = _child()
    data = make_pptx(
        [_slide("Stoichiometry", "Mole ratios\ncome from the balanced equation"),
         _slide("Agenda"),
         _slide("Hidden draft", hidden=True),
         _slide(),  # no text
         _slide("Limiting reactant", extra="<p:graphicFrame><a:tbl><a:tr><a:tc><p:txBody><a:p><a:r><a:t>Cell text"
                                           "</a:t></a:r></a:p></p:txBody></a:tc></a:tr></a:tbl></p:graphicFrame>")],
        order=[2, 1, 3, 4, 5],  # slide2.xml is shown first
        parts={"ppt/notesSlides/notesSlide1.xml": _slide("Speaker notes are never read")},
    )  # fmt: skip
    result = _extract(child, data, tmp_path)
    assert result["status"] == "ok" and result["page_count"] == 5
    assert result["pages"] == [
        {"page": 1, "text": "Agenda"},
        {"page": 2, "text": "Stoichiometry\nMole ratios\ncome from the balanced equation"},
        {"page": 5, "text": "Limiting reactant\nCell text"},
    ]


@pytest.mark.parametrize("case", ["dtd", "not_a_presentation", "broken_xml", "no_slides", "missing_slide", "not_zip"])
def test_damaged_or_unsafe_packages_are_invalid(tmp_path, case):
    child = _child()
    if case == "dtd":
        data = make_pptx([f'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><p:sld xmlns:p="{P}">&a;</p:sld>'])
    elif case == "not_a_presentation":
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("word/document.xml", "<w:document/>")
        data = buffer.getvalue()
    elif case == "broken_xml":
        data = make_pptx(["<p:sld"])
    elif case == "no_slides":
        data = make_pptx([], order=[])
    elif case == "missing_slide":
        data = make_pptx([_slide("One")], order=[1, 2])
    else:
        data = b"PK\x03\x04 but not really a zip archive"
    assert _refused(child, data, tmp_path) == "invalid_pptx"


def test_limits_apply_to_slides_text_and_part_size(tmp_path, monkeypatch):
    child = _child()
    assert _refused(child, make_pptx([_slide("x")] * 3), tmp_path, max_pages=2) == "too_many_pages"
    assert _refused(child, make_pptx([_slide("a" * 60), _slide("b" * 60)]), tmp_path, max_chars=100) == "too_much_text"
    monkeypatch.setattr(child, "MAX_XML_PART_BYTES", 64)
    assert _refused(child, make_pptx([_slide("a" * 200)]), tmp_path) == "processing_limit"


def test_a_pdf_still_goes_to_the_pdf_reader(tmp_path):
    from tests.pdf_samples import make_pdf

    path = tmp_path / "doc.pdf"
    path.write_bytes(make_pdf())
    fd = os.open(path, os.O_RDONLY)
    try:
        assert not _child()._is_zip(fd)
    finally:
        os.close(fd)


def test_invalid_pptx_is_a_permanent_public_failure():
    from app.ingestion.jobs import PUBLIC_MESSAGES

    assert "invalid_pptx" in extraction.PERMANENT_CODES and "PowerPoint" in PUBLIC_MESSAGES["invalid_pptx"]


@linux_only
def test_the_real_extractor_process_reads_a_pptx(tmp_path):
    path = tmp_path / "deck.pptx"
    path.write_bytes(make_pptx([_slide("Kinetics"), _slide("Rate laws")]))
    fd = os.open(path, os.O_RDONLY)
    try:
        result = extract_pdf(fd, LIMITS)
    finally:
        os.close(fd)
    assert result.page_count == 2 and result.pages == ((1, "Kinetics"), (2, "Rate laws"))
    path.write_bytes(make_pptx([f'<?xml version="1.0"?><!DOCTYPE x><p:sld xmlns:p="{P}"/>']))
    fd = os.open(path, os.O_RDONLY)
    try:
        with pytest.raises(ExtractionFailed) as caught:
            extract_pdf(fd, LIMITS)
    finally:
        os.close(fd)
    assert caught.value.code == "invalid_pptx" and caught.value.permanent


# --- upload checks and labels ----------------------------------------------------------------------------------


class _Sink:
    def __init__(self):
        self.data = bytearray()

    def write(self, chunk: bytes) -> None:
        self.data += chunk


def test_pptx_uploads_are_accepted_by_extension_type_and_signature():
    for declared in (PPTX_MEDIA_TYPE, "application/zip", "application/octet-stream", None):
        assert check_declared_type("Week 3.PPTX", declared) == PPTX_MEDIA_TYPE
    assert check_declared_type("Week 3.pdf", "application/pdf") == PDF_MEDIA_TYPE
    for name, declared in (("Week 3.pptx", "text/plain"), ("Week 3.ppt", "application/vnd.ms-powerpoint")):
        with pytest.raises(ApiError) as caught:
            check_declared_type(name, declared)
        assert caught.value.status_code == 415

    deck = make_pptx([_slide("One")])
    sink = _Sink()
    facts = copy_and_inspect(io.BytesIO(deck), sink, name="deck.pptx", max_bytes=10_000_000, media_type=PPTX_MEDIA_TYPE)
    assert facts.size_bytes == len(deck) and bytes(sink.data) == deck
    for bad in (b"%PDF-1.7 not a deck", deck[:-30], b"plain text"):
        with pytest.raises(ApiError) as caught:
            copy_and_inspect(io.BytesIO(bad), _Sink(), name="deck.pptx", max_bytes=10_000_000, media_type=PPTX_MEDIA_TYPE)
        assert (caught.value.status_code, caught.value.code) == (422, "invalid_pptx")
    with pytest.raises(ApiError) as caught:  # and a zip is still not a PDF
        copy_and_inspect(io.BytesIO(deck), _Sink(), name="deck.pdf", max_bytes=10_000_000)
    assert caught.value.code == "invalid_pdf"


def test_a_pptx_page_is_labelled_as_its_slide():
    assert public_locator({"page": 3}, PPTX_MEDIA_TYPE) == "Slide 3"
    assert public_locator({"page": 3}, PDF_MEDIA_TYPE) == public_locator({"page": 3}) == "Page 3"
    assert (locator_label(4, PPTX_MEDIA_TYPE), locator_label(4, PDF_MEDIA_TYPE)) == ("slide 4", "p. 4")


# --- upload -> parse (disposable database) --------------------------------------------------------------------


@linux_only
def test_an_uploaded_pptx_is_parsed_into_one_section_per_slide_with_text(api, world):
    from app.ingestion import pipeline

    professor = world.user("professor")
    course = world.course(professor, code="CHEM 101")
    deck = make_pptx([_slide("Equilibrium"), _slide(), _slide("Le Chatelier's principle")])
    response = api.as_user(professor).upload(course, deck, filename="Week 5.pptx", content_type=PPTX_MEDIA_TYPE)
    assert response.status_code == 202, response.text
    document = response.json()["id"]
    assert world.scalar("SELECT mime_type FROM documents WHERE id = :d", d=document) == PPTX_MEDIA_TYPE
    job = world.scalar("SELECT id FROM ingestion_jobs WHERE document_id = :d AND kind = 'parse'", d=document)

    ctx = pipeline.WorkerContext(api.session_factory, api.storage, api.settings)
    assert pipeline.run_parse_job(job, ctx).outcome == "succeeded"
    assert world.scalar("SELECT page_count FROM documents WHERE id = :d", d=document) == 3
    sections = world.rows("SELECT ordinal, locator, text FROM document_sections WHERE document_id = :d ORDER BY ordinal",
                          d=document)  # fmt: skip
    assert [(s["ordinal"], s["locator"], s["text"]) for s in sections] == [
        (0, {"page": 1}, "Equilibrium"), (1, {"page": 3}, "Le Chatelier's principle")]

    fake = api.as_user(professor).upload(course, b"PK\x03\x04 truncated", filename="Broken.pptx", content_type=None)
    assert (fake.status_code, fake.json()["code"]) == (422, "invalid_pptx")
