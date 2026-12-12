"""Office Open XML documents: safe package inspection and text extraction.

Upload uses ``inspect_office_package`` to recognise DOCX, XLSX and PPTX from their bytes;
the ingestion worker uses ``extract_office_text``, which inspects the package again before
any parser reads it.
"""
from io import BytesIO
import re
from xml.etree import ElementTree
import zipfile

DOCX_MIME_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
XLSX_MIME_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PPTX_MIME_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
OFFICE_MIME_TYPES = (DOCX_MIME_TYPE, XLSX_MIME_TYPE, PPTX_MIME_TYPE)

# Content type of each format's main part; templates and macro-enabled variants differ.
_MAIN_PART_TYPES = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml": DOCX_MIME_TYPE,
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml": XLSX_MIME_TYPE,
    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml": PPTX_MIME_TYPE,
}
_CONTENT_TYPES_NAMESPACE = "{http://schemas.openxmlformats.org/package/2006/content-types}"

MAX_ZIP_ENTRIES = 10_000
MAX_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024
# Only large entries are checked: small XML parts compress well without being a bomb.
MAX_COMPRESSION_RATIO = 200
_RATIO_CHECK_MIN_BYTES = 1024 * 1024
_SCAN_CHUNK_BYTES = 1024 * 1024
_DOCTYPE = b"<!doctype"
_UTF8_BOM = b"\xef\xbb\xbf"
_XML_ENCODING = re.compile(rb"""^<\?xml[^>]*\bencoding\s*=\s*["']([^"']*)["']""")


class UnsupportedDocumentError(ValueError):
    """The bytes are not a safe DOCX, XLSX or PPTX package."""


def _is_xml_part(name: str) -> bool:
    return name.lower().endswith((".xml", ".rels"))


def _is_utf8_xml_start(chunk: bytes) -> bool:
    """Tell whether a part starts as ASCII-compatible UTF-8 XML.

    The DOCTYPE scan looks for ASCII bytes, so a part in UTF-16, UTF-32 or EBCDIC could
    hide one; Office writes UTF-8, so any other encoding is refused instead.
    """
    head = chunk.removeprefix(_UTF8_BOM).lstrip(b" \t\r\n")
    if not head:
        return True
    if not head.startswith(b"<") or b"\x00" in head[:1024]:
        return False
    declared = _XML_ENCODING.match(head)
    return declared is None or declared.group(1).lower() in (b"utf-8", b"utf8")


def _has_doctype(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bool:
    """Scan one part for a DOCTYPE declaration without loading it whole.

    A part that is not UTF-8 XML counts as having one, because the scan cannot see it.
    """
    tail = b""
    with archive.open(info) as part:
        first = True
        while chunk := part.read(_SCAN_CHUNK_BYTES):
            if first and not _is_utf8_xml_start(chunk):
                return True
            first = False
            window = (tail + chunk).lower()
            if _DOCTYPE in window:
                return True
            tail = window[-(len(_DOCTYPE) - 1):]
    return False


def inspect_office_package(content: bytes) -> str:
    """Recognise a DOCX, XLSX or PPTX package from its bytes and check it is safe to parse.

    OOXML never needs a DTD, so any part with ``<!DOCTYPE`` is refused, and so is any
    XML part not in UTF-8, where the byte scan could miss one; this blocks
    external entities and entity expansion before a parser sees the part. Python's
    ``zipfile`` stops each part at its declared size, so the declared sizes bound
    decompression.

    Args:
        content: The uploaded or stored file bytes.

    Returns:
        The document's MIME type, one of ``OFFICE_MIME_TYPES``.

    Raises:
        UnsupportedDocumentError: The bytes are not a ZIP, have too many entries or too
            much uncompressed data, contain an encrypted or highly compressed entry, a
            macro project, a DOCTYPE, or no DOCX, XLSX or PPTX main part.
    """
    try:
        with zipfile.ZipFile(BytesIO(content)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_ZIP_ENTRIES:
                raise UnsupportedDocumentError("too many entries")
            if sum(info.file_size for info in entries) > MAX_UNCOMPRESSED_BYTES:
                raise UnsupportedDocumentError("uncompressed size too large")
            for info in entries:
                if info.flag_bits & 0x1:
                    raise UnsupportedDocumentError("encrypted entry")
                if (info.file_size > _RATIO_CHECK_MIN_BYTES
                        and info.file_size > MAX_COMPRESSION_RATIO * max(info.compress_size, 1)):
                    raise UnsupportedDocumentError("compression ratio too high")
                if info.filename.lower().endswith("vbaproject.bin"):
                    raise UnsupportedDocumentError("macro project")
            names = {info.filename: info for info in entries}
            if "[Content_Types].xml" not in names:
                raise UnsupportedDocumentError("not an Office package")
            for info in entries:
                if _is_xml_part(info.filename) and _has_doctype(archive, info):
                    raise UnsupportedDocumentError("DOCTYPE in package part")
            root = ElementTree.fromstring(archive.read("[Content_Types].xml"))
    except UnsupportedDocumentError:
        raise
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ElementTree.ParseError, OSError,
            EOFError, ValueError, RuntimeError, NotImplementedError) as error:
        raise UnsupportedDocumentError("unreadable package") from error

    found: set[str] = set()
    for override in root.iter(f"{_CONTENT_TYPES_NAMESPACE}Override"):
        content_type = (override.get("ContentType") or "").lower()
        if "macroenabled" in content_type:
            raise UnsupportedDocumentError("macro-enabled document")
        mime_type = _MAIN_PART_TYPES.get(content_type)
        if mime_type is not None:
            found.add(mime_type)
    if len(found) != 1:
        raise UnsupportedDocumentError("not a DOCX, XLSX or PPTX document")
    return found.pop()


def extract_office_text(content: bytes, mime_type: str) -> tuple[str, list[int] | None]:
    """Extract the text of a DOCX, XLSX or PPTX document after inspecting the package.

    DOCX gives paragraphs and table rows in document order, table cells joined by
    ``" | "``. XLSX gives cell values only (no formulas), one ``Sheet: <name>`` block per
    worksheet that has a value, with tab-separated non-empty rows. PPTX gives the text of each slide's
    shapes and tables; slides are joined by one line break and their start offsets are
    returned, so slide numbers act as page numbers in citations. Speaker notes are left out.

    Args:
        content: The stored file bytes.
        mime_type: The stored MIME type; the package must match it.

    Returns:
        The text, and for PPTX the character offset at which each slide starts; ``None``
        for DOCX and XLSX.

    Raises:
        UnsupportedDocumentError: The package is unsafe or is not ``mime_type``.
    """
    if inspect_office_package(content) != mime_type:
        raise UnsupportedDocumentError("package does not match the stored type")
    if mime_type == DOCX_MIME_TYPE:
        return _docx_text(content), None
    if mime_type == XLSX_MIME_TYPE:
        return _xlsx_text(content), None
    return _pptx_text(content)


def _docx_text(content: bytes) -> str:
    from docx import Document as WordDocument
    from docx.table import Table

    lines: list[str] = []
    for block in WordDocument(BytesIO(content)).iter_inner_content():
        if isinstance(block, Table):
            for row in block.rows:
                # A merged cell appears once per grid column it spans; keep it once.
                cells, seen = [], set()
                for cell in row.cells:
                    if id(cell._tc) not in seen:
                        seen.add(id(cell._tc))
                        cells.append(cell.text.strip())
                if any(cells):
                    lines.append(" | ".join(cells))
        else:
            lines.append(block.text)
    return "\n".join(lines)


def _xlsx_text(content: bytes) -> str:
    from openpyxl import load_workbook

    workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
    try:
        lines: list[str] = []
        for sheet in workbook.worksheets:
            rows: list[str] = []
            for row in sheet.iter_rows(values_only=True):
                values = ["" if value is None else str(value) for value in row]
                while values and not values[-1].strip():
                    values.pop()
                if any(value.strip() for value in values):
                    rows.append("\t".join(values))
            # An empty sheet adds no heading, so an empty workbook stays empty_content.
            if rows:
                lines.append(f"Sheet: {sheet.title}")
                lines.extend(rows)
        return "\n".join(lines)
    finally:
        workbook.close()


def _shape_texts(shapes) -> list[str]:
    from pptx.shapes.group import GroupShape

    texts: list[str] = []
    for shape in shapes:
        if isinstance(shape, GroupShape):
            texts.extend(_shape_texts(shape.shapes))
        elif getattr(shape, "has_table", False) and shape.has_table:
            for row in shape.table.rows:
                cells = [cell.text.strip() for cell in row.cells]
                if any(cells):
                    texts.append(" | ".join(cells))
        elif getattr(shape, "has_text_frame", False) and shape.has_text_frame:
            if shape.text_frame.text.strip():
                texts.append(shape.text_frame.text)
    return texts


def _pptx_text(content: bytes) -> tuple[str, list[int]]:
    from pptx import Presentation

    slides = ["\n".join(_shape_texts(slide.shapes)) for slide in Presentation(BytesIO(content)).slides]
    starts, offset = [], 0
    for slide in slides:
        starts.append(offset)
        offset += len(slide) + 1
    return "\n".join(slides), starts
