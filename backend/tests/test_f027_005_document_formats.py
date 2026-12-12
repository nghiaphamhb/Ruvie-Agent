"""Verify F027-005 format detection, safe extraction, upload and ingestion."""

from datetime import datetime, timezone
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import quote
from uuid import uuid4
import zipfile

from docx import Document as WordDocument
from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import Workbook
from pptx import Presentation
from pptx.util import Inches
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import test_f005_007_e2e as fixtures
from ruvie.adapters.blob_storage import BlobStore
from ruvie.api.admin.documents import router as upload_router
from ruvie.api.documents import router as content_router
from ruvie.config import EmbeddingProfile
from ruvie.dependencies import get_authenticated_user_id, get_blob_store, get_session
from ruvie.models import Document, DocumentChunk, IngestionJob, IngestionJobState, Project, User
from ruvie.services.documents.content import DocumentContent
from ruvie.services.documents.formats import (
    DOCX_MIME_TYPE, XLSX_MIME_TYPE, PPTX_MIME_TYPE,
    MAX_ZIP_ENTRIES, MAX_UNCOMPRESSED_BYTES, MAX_COMPRESSION_RATIO,
    UnsupportedDocumentError, extract_office_text, inspect_office_package,
)
from ruvie.services.documents.ingestion import (
    MAX_CHUNKS_PER_DOCUMENT, DocumentIngestionWorker, TextExtractor, chunk_pages,
)
from ruvie.services.documents.library_view import DocumentView
from ruvie.services.documents.upload import (
    DocumentUploadRequest, DocumentUploadService, UploadTarget,
    UploadValidationError, detect_mime_type,
)

ORIGIN = "https://document-formats.test"
PROFILE = EmbeddingProfile("baai/bge-m3", 1024, "cosine")
PDF = b"%PDF-1.4\nMinimal detection fixture\n%%EOF"
TEXT = "Hướng dẫn\tПример\r\nNext line".encode("utf-8")
MAIN_TYPES = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml",
)
SECURITY_HEADERS = {
    "cache-control": "private, no-store",
    "x-content-type-options": "nosniff",
    "content-security-policy": "sandbox",
}


def _manifest(*types):
    overrides = "".join(
        f'<Override PartName="/part{index}.xml" ContentType="{content_type}"/>'
        for index, content_type in enumerate(types)
    )
    return ('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            + overrides + "</Types>").encode()


def _zip(parts, compression=zipfile.ZIP_STORED):
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=compression) as package:
        for name, value in parts:
            package.writestr(name, value)
    return buffer.getvalue()


def _package(*extra, manifest=None, compression=zipfile.ZIP_STORED):
    return _zip([
        ("[Content_Types].xml", _manifest(MAIN_TYPES[0]) if manifest is None else manifest),
        *extra,
    ], compression)


def _patch_central(content, offset, fmt, value):
    result = bytearray(content)
    central = result.index(b"PK\x01\x02")
    struct.pack_into(fmt, result, central + offset, value)
    return bytes(result)


@lru_cache(maxsize=1)
def _docx():
    document = WordDocument()
    document.add_paragraph("Before table")
    table = document.add_table(rows=3, cols=3)
    table.cell(0, 0).text = "Merged"
    table.cell(0, 0).merge(table.cell(0, 1))
    table.cell(0, 2).text = "Last"
    table.cell(1, 0).text = "A"
    table.cell(1, 1).text = "B"
    table.cell(1, 2).text = "C"
    document.add_paragraph("After table")
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


@lru_cache(maxsize=1)
def _xlsx():
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sales"
    sheet.append(["Name", "Count", None, None])
    sheet.append([None, None, None, None])
    sheet.append(["Widget", 12, 3.5, None])
    sheet.append([None, "Middle", None, None])
    sheet.append(["=SUM(B3:C3)"])
    sheet.append([datetime(2026, 12, 12)])
    workbook.create_sheet("Second").append(["Other", False])
    buffer = BytesIO()
    try:
        workbook.save(buffer)
        return buffer.getvalue()
    finally:
        workbook.close()


def _empty_xlsx():
    workbook = Workbook()
    workbook.active.title = "Empty"
    workbook.create_sheet("Also empty")
    buffer = BytesIO()
    try:
        workbook.save(buffer)
        return buffer.getvalue()
    finally:
        workbook.close()


def _textbox(shapes, value):
    shape = shapes.add_textbox(Inches(1), Inches(1), Inches(3), Inches(1))
    shape.text_frame.text = value


@lru_cache(maxsize=2)
def _pptx(blank_middle=False):
    presentation = Presentation()
    first = presentation.slides.add_slide(presentation.slide_layouts[6])
    _textbox(first.shapes, "First slide")
    group = first.shapes.add_group_shape()
    _textbox(group.shapes, "Grouped")
    nested = group.shapes.add_group_shape()
    _textbox(nested.shapes, "Nested")
    table = first.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
    table.cell(0, 0).text = "Left"
    table.cell(0, 1).text = "Right"
    first.notes_slide.notes_text_frame.text = "SECRET speaker notes"
    if blank_middle:
        presentation.slides.add_slide(presentation.slide_layouts[6])
    last = presentation.slides.add_slide(presentation.slide_layouts[6])
    _textbox(last.shapes, "Second slide")
    last.notes_slide.notes_text_frame.text = "SECRET last notes"
    buffer = BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()


def _empty_pptx():
    presentation = Presentation()
    for _ in range(2):
        presentation.slides.add_slide(presentation.slide_layouts[6])
    buffer = BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()


def _supported():
    return (
        ("pdf", "application/pdf", PDF),
        ("txt", "text/plain", TEXT),
        ("csv", "text/csv", b"name,count\nWidget,12\n"),
        ("md", "text/markdown", b"# Heading\nBody"),
        ("docx", DOCX_MIME_TYPE, _docx()),
        ("xlsx", XLSX_MIME_TYPE, _xlsx()),
        ("pptx", PPTX_MIME_TYPE, _pptx()),
    )


@lru_cache(maxsize=1)
def _unsafe_office():
    valid = _package()
    encrypted = bytearray(_patch_central(valid, 8, "<H", 1))
    struct.pack_into("<H", encrypted, 6, 1)
    corrupt = valid.replace(b"<Types", b"!Types", 1)
    doctype = b'<!DOCTYPE x [<!ENTITY leak SYSTEM "file:///never-read">]><x>&leak;</x>'
    return (
        ("plain_zip", _zip([("readme.txt", b"not Office")]), "not an Office package"),
        ("no_main_type", _package(manifest=_manifest()), "not a DOCX"),
        ("template", _package(manifest=_manifest(MAIN_TYPES[0].replace("document.main", "template.main"))),
         "not a DOCX"),
        ("ambiguous_types", _package(manifest=_manifest(*MAIN_TYPES[:2])), "not a DOCX"),
        ("macro_type", _package(manifest=_manifest(
            "application/vnd.ms-word.document.macroEnabled.main+xml")), "macro-enabled"),
        ("macro_with_safe_type", _package(manifest=_manifest(
            MAIN_TYPES[0], "application/vnd.ms-excel.sheet.macroEnabled.main+xml")), "macro-enabled"),
        ("vba", _package(("word/VBAProject.BIN", b"macro")), "macro project"),
        ("doctype_xml", _package(("word/document.xml", doctype)), "DOCTYPE"),
        ("doctype_rels", _package(("_rels/.RELS", doctype.replace(b"DOCTYPE", b"dOcTyPe"))), "DOCTYPE"),
        ("doctype_manifest", _package(manifest=doctype), "DOCTYPE"),
        ("doctype_split", _package(("word/other.xml", b" " * (1024 * 1024 - 4) + doctype)), "DOCTYPE"),
        ("entries", _package(*[(f"p{i}.bin", b"") for i in range(10_000)]), "too many entries"),
        ("declared_size", _patch_central(valid, 24, "<I", 1024 ** 3 + 1), "uncompressed size"),
        ("ratio", _package(("large.bin", b"A" * (1024 * 1024 + 1)),
                           compression=zipfile.ZIP_DEFLATED), "compression ratio"),
        ("encrypted", bytes(encrypted), "encrypted"),
        ("truncated", valid[:-12], "unreadable"),
        ("corrupt_crc", corrupt, "unreadable"),
        ("malformed_manifest", _package(manifest=b"<Types>"), "unreadable"),
    )


class FormatDetectionTests(unittest.TestCase):
    def test_detect_all_seven_supported_types(self):
        for extension, mime, content in _supported():
            with self.subTest(extension=extension):
                self.assertEqual(detect_mime_type(content, f"file.{extension}"), mime)

    def test_text_extensions_are_case_insensitive_and_accept_windows_paths(self):
        for filename, mime in (
            ("report.CSV", "text/csv"), (r"C:\fakepath\REPORT.CsV", "text/csv"),
            ("README.MD", "text/markdown"), ("README.MARKDOWN", "text/markdown"),
            (r"C:\fakepath\guide.MarkDown", "text/markdown"),
            ("/tmp/guide.md", "text/markdown"), ("note.txt", "text/plain"),
            ("data.csv.txt", "text/plain"), (None, "text/plain"),
            ("fake.docx", "text/plain"), ("fake.xlsx", "text/plain"),
            ("fake.pptx", "text/plain"), ("fake.pdf", "text/plain"),
        ):
            with self.subTest(filename=filename):
                self.assertEqual(detect_mime_type(TEXT, filename), mime)

    def test_binary_content_takes_precedence_over_filename(self):
        for extension, mime, content in _supported():
            if extension in ("pdf", "docx", "xlsx", "pptx"):
                for filename in (None, "misleading.txt", "misleading.csv", "misleading.md"):
                    with self.subTest(mime=mime, filename=filename):
                        self.assertEqual(detect_mime_type(content, filename), mime)

    def test_office_inspector_recognizes_generated_packages(self):
        for content, mime in ((_docx(), DOCX_MIME_TYPE), (_xlsx(), XLSX_MIME_TYPE), (_pptx(), PPTX_MIME_TYPE)):
            with self.subTest(mime=mime):
                self.assertEqual(inspect_office_package(content), mime)

    def test_reject_unsafe_packages_before_extraction(self):
        for name, content, reason in _unsafe_office():
            with self.subTest(case=name):
                with self.assertRaisesRegex(UnsupportedDocumentError, reason):
                    inspect_office_package(content)
                with self.assertRaises(UploadValidationError):
                    detect_mime_type(content, "safe.docx")

    def test_utf16_doctype_is_rejected_in_xml_parts_and_manifest(self):
        doctype = '<!DOCTYPE x [<!ENTITY leak SYSTEM "file:///never-read">]>'
        for encoding in ("utf-16-le", "utf-16-be"):
            for part in ("word/extra.xml", "[Content_Types].xml"):
                xml = _manifest(MAIN_TYPES[0]).decode() if part == "[Content_Types].xml" else "<x>&leak;</x>"
                encoded = ('<?xml version="1.0" encoding="UTF-16"?>' + doctype + xml).encode(encoding)
                content = _package(manifest=encoded) if part == "[Content_Types].xml" else _package((part, encoded))
                with self.subTest(encoding=encoding, part=part):
                    with self.assertRaises(UploadValidationError):
                        detect_mime_type(content, "unsafe.docx")

    def test_reject_non_zip_and_invalid_utf8(self):
        for content in (b"not a zip", b"PK\x03\x04broken", b"\xff\xfe", b"\xc3("):
            with self.subTest(content=content):
                with self.assertRaises(UnsupportedDocumentError):
                    inspect_office_package(content)
        for content in (b"PK\x03\x04broken", b"\xff\xfe", b"\xc3(", b""):
            with self.subTest(content=content), self.assertRaises(UploadValidationError):
                detect_mime_type(content, "file.csv")

    def test_reject_controls_but_keep_tabs_and_line_breaks(self):
        for codepoint in (*range(32), *range(127, 160)):
            if codepoint in (9, 10, 13):
                continue
            with self.subTest(codepoint=codepoint), self.assertRaises(UploadValidationError):
                detect_mime_type(("text" + chr(codepoint)).encode(), "file.md")
        self.assertEqual(detect_mime_type(TEXT), "text/plain")

    def test_safety_limits_match_contract(self):
        self.assertEqual((MAX_ZIP_ENTRIES, MAX_UNCOMPRESSED_BYTES, MAX_COMPRESSION_RATIO),
                         (10_000, 1024 ** 3, 200))
        self.assertEqual(MAX_CHUNKS_PER_DOCUMENT, 5_000)

    def test_small_highly_compressed_parts_are_allowed(self):
        content = _package(("small.bin", b"A" * (1024 * 1024)), compression=zipfile.ZIP_DEFLATED)
        self.assertEqual(inspect_office_package(content), DOCX_MIME_TYPE)

    def test_entry_count_and_uncompressed_size_limits_are_inclusive(self):
        content = _package(("extra.bin", b"extra"))
        with zipfile.ZipFile(BytesIO(content)) as package:
            size = sum(info.file_size for info in package.infolist())
        with patch("ruvie.services.documents.formats.MAX_ZIP_ENTRIES", 2), \
                patch("ruvie.services.documents.formats.MAX_UNCOMPRESSED_BYTES", size):
            self.assertEqual(inspect_office_package(content), DOCX_MIME_TYPE)
        with patch("ruvie.services.documents.formats.MAX_UNCOMPRESSED_BYTES", size - 1):
            with self.assertRaisesRegex(UnsupportedDocumentError, "uncompressed size"):
                inspect_office_package(content)


class FormatExtractionTests(unittest.TestCase):
    def test_docx_preserves_body_order_and_extracts_merged_cells_once(self):
        expected = "Before table\nMerged | Last\nA | B | C\nAfter table"
        self.assertEqual(extract_office_text(_docx(), DOCX_MIME_TYPE), (expected, None))
        self.assertEqual(TextExtractor().extract_with_pages(_docx(), DOCX_MIME_TYPE), (expected, None))
        self.assertEqual(TextExtractor().extract(_docx(), DOCX_MIME_TYPE), expected)

    def test_xlsx_extracts_values_and_sheet_order_without_uncached_formulas(self):
        expected = ("Sheet: Sales\nName\tCount\nWidget\t12\t3.5\n\tMiddle\n"
                    "2026-12-12 00:00:00\nSheet: Second\nOther\tFalse")
        self.assertEqual(extract_office_text(_xlsx(), XLSX_MIME_TYPE), (expected, None))
        self.assertEqual(TextExtractor().extract_with_pages(_xlsx(), XLSX_MIME_TYPE), (expected, None))

    def test_pptx_extracts_groups_and_tables_but_excludes_notes(self):
        first = "First slide\nGrouped\nNested\nLeft | Right"
        expected = first + "\nSecond slide"
        self.assertEqual(extract_office_text(_pptx(), PPTX_MIME_TYPE), (expected, [0, len(first) + 1]))
        self.assertEqual(TextExtractor().extract(_pptx(), PPTX_MIME_TYPE), expected)
        self.assertNotIn("SECRET", expected)

    def test_pptx_offsets_map_to_one_based_slides_and_exclusive_ends(self):
        text, starts = TextExtractor().extract_with_pages(_pptx(), PPTX_MIME_TYPE)
        self.assertEqual(chunk_pages(starts, 0, starts[1]), (1, 1))
        self.assertEqual(chunk_pages(starts, starts[1], len(text)), (2, 2))
        self.assertEqual(chunk_pages(starts, starts[1] - 2, starts[1] + 1), (1, 2))

    def test_blank_slide_keeps_later_slide_numbers(self):
        text, starts = TextExtractor().extract_with_pages(_pptx(True), PPTX_MIME_TYPE)
        self.assertEqual(len(starts), 3)
        self.assertEqual(starts[2], starts[1] + 1)
        self.assertEqual(text[starts[2]:], "Second slide")
        self.assertEqual(chunk_pages(starts, starts[2], len(text)), (3, 3))

    def test_csv_and_markdown_are_unchanged_utf8_without_pages(self):
        for mime in ("text/plain", "text/csv", "text/markdown"):
            with self.subTest(mime=mime):
                self.assertEqual(TextExtractor().extract_with_pages(TEXT, mime), (TEXT.decode(), None))

    def test_stored_mime_must_match_office_package(self):
        for content, actual in ((_docx(), DOCX_MIME_TYPE), (_xlsx(), XLSX_MIME_TYPE), (_pptx(), PPTX_MIME_TYPE)):
            for stored in (DOCX_MIME_TYPE, XLSX_MIME_TYPE, PPTX_MIME_TYPE):
                if stored != actual:
                    with self.subTest(actual=actual, stored=stored):
                        with self.assertRaisesRegex(UnsupportedDocumentError, "stored type"):
                            TextExtractor().extract_with_pages(content, stored)

    def test_extraction_reinspects_unsafe_packages(self):
        for name, content, _ in _unsafe_office():
            with self.subTest(case=name), self.assertRaises(UnsupportedDocumentError):
                extract_office_text(content, DOCX_MIME_TYPE)


class FormatUploadTests(unittest.TestCase):
    def setUp(self):
        self.session = MagicMock(spec=Session)
        self.session.scalar.return_value = Project(id="project-alpha", archived_at=None)
        self.blob = MagicMock(spec=BlobStore)
        self.blob.put.return_value = "file:///private/document"
        app = FastAPI()
        app.state.settings = SimpleNamespace(auth_allowed_origins=(ORIGIN,), embedding_profile=PROFILE)
        app.include_router(upload_router)
        app.dependency_overrides[get_authenticated_user_id] = lambda: "admin"
        app.dependency_overrides[get_session] = lambda: self.session
        app.dependency_overrides[get_blob_store] = lambda: self.blob
        self.client = TestClient(app, base_url=ORIGIN)
        self.addCleanup(self.client.close)
        for target, kwargs in (
            ("ruvie.api.admin.documents.verify_csrf", {}),
            ("ruvie.services.accounts.AdminAccountService.require_admin", {}),
            ("ruvie.services.documents.upload.DocumentUploadService._receipt_for",
             {"side_effect": self._receipt}),
        ):
            mocked = patch(target, **kwargs)
            mocked.start()
            self.addCleanup(mocked.stop)

    def _receipt(self, actor, request_id):
        for call in self.session.add.call_args_list:
            document = call.args[0]
            if isinstance(document, Document) and document.upload_request_id == request_id:
                return DocumentView(
                    document.id, document.title, document.original_filename, document.mime_type,
                    document.size_bytes, "pending", datetime.now(timezone.utc), actor, "Admin", None,
                )
        return None

    def _post(self, content, filename, client_type="application/octet-stream", project=False):
        self.session.reset_mock()
        self.blob.reset_mock()
        url = "/admin/documents/projects/project-alpha" if project else "/admin/documents/company"
        return self.client.post(
            url, data={"request_id": str(uuid4()), "title": "Guide"},
            files={"file": (filename, content, client_type)}, headers={"Origin": ORIGIN},
        )

    def test_upload_persists_detected_mime_suffix_hash_and_job_for_each_type(self):
        for extension, mime, content in _supported():
            with self.subTest(extension=extension):
                response = self._post(content, f"guide.{extension}", "image/png")
                self.assertEqual(response.status_code, 202, response.text)
                document, job = [call.args[0] for call in self.session.add.call_args_list]
                self.assertIsInstance(document, Document)
                self.assertIsInstance(job, IngestionJob)
                self.assertEqual((document.mime_type, document.original_filename, document.size_bytes),
                                 (mime, f"guide.{extension}", len(content)))
                self.assertEqual(document.content_hash, sha256(content).hexdigest())
                self.assertEqual(job.document_id, document.id)
                self.blob.put.assert_called_once_with(
                    key=f"company/documents/{document.id}.{extension}", content=content, mime_type=mime,
                )
                self.assertEqual(response.json()["document"]["mime_type"], mime)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertNotIn("file:///", response.text)
                self.assertNotIn("blob_uri", response.text)

    def test_default_filenames_and_blob_extensions_follow_detected_type(self):
        for extension, mime, content in _supported():
            with self.subTest(extension=extension):
                self.session.reset_mock()
                self.blob.reset_mock()
                view = DocumentUploadService(self.session, self.blob, PROFILE).upload(
                    DocumentUploadRequest("admin", UploadTarget.company(), str(uuid4()), "Guide", None, content),
                )
                expected_extension = extension if extension not in ("csv", "md") else "txt"
                expected_mime = mime if extension not in ("csv", "md") else "text/plain"
                self.assertEqual(view.original_filename, f"document.{expected_extension}")
                self.assertEqual(view.mime_type, expected_mime)
                self.assertTrue(self.blob.put.call_args.kwargs["key"].endswith(f".{expected_extension}"))
        for mime, extension in (("text/csv", "csv"), ("text/markdown", "md")):
            with self.subTest(mime=mime):
                self.assertEqual(DocumentUploadService._clean_filename(None, mime), f"document.{extension}")

    def test_office_misleading_name_and_text_office_name_ignore_client_type(self):
        for filename, content, mime, extension, client_type in (
            (r"C:\fakepath\renamed.txt", _docx(), DOCX_MIME_TYPE, "docx", "text/plain"),
            ("renamed.pdf", _xlsx(), XLSX_MIME_TYPE, "xlsx", "application/pdf"),
            ("renamed.csv", _pptx(), PPTX_MIME_TYPE, "pptx", "text/csv"),
            ("renamed.docx", TEXT, "text/plain", "txt", DOCX_MIME_TYPE),
            (r"C:\fakepath\README.MARKDOWN", TEXT, "text/markdown", "md", "image/png"),
        ):
            with self.subTest(filename=filename):
                response = self._post(content, filename, client_type)
                self.assertEqual(response.status_code, 202, response.text)
                self.assertEqual(response.json()["document"]["mime_type"], mime)
                self.assertEqual(response.json()["document"]["original_filename"], filename.replace("\\", "/").split("/")[-1])
                self.assertTrue(self.blob.put.call_args.kwargs["key"].endswith(f".{extension}"))

    def test_project_upload_uses_new_format_suffix(self):
        response = self._post(_pptx(), "slides.pptx", "text/plain", project=True)
        self.assertEqual(response.status_code, 202, response.text)
        document = self.session.add.call_args_list[0].args[0]
        self.assertEqual((document.scope, document.project_id), ("project", "project-alpha"))
        self.assertEqual(self.blob.put.call_args.kwargs["key"],
                         f"projects/project-alpha/documents/{document.id}.pptx")

    def test_every_unsafe_package_returns_422_without_blob_or_rows(self):
        cases = [(name, content) for name, content, _ in _unsafe_office()]
        cases.extend((("invalid_utf8", b"\xff\xfe"), ("control", b"hello\x00")))
        for project in (False, True):
            for name, content in cases:
                with self.subTest(case=name, project=project):
                    response = self._post(content, "innocent.docx", DOCX_MIME_TYPE, project=project)
                    self.assertEqual(response.status_code, 422, response.text)
                    self.assertEqual(response.json(), {"detail": {"code": "file_type_unsupported"}})
                    self.assertEqual(response.headers["cache-control"], "no-store")
                    self.blob.put.assert_not_called()
                    self.session.add.assert_not_called()


class FormatContentRouteTests(unittest.TestCase):
    def setUp(self):
        app = FastAPI()
        app.include_router(content_router)
        app.dependency_overrides[get_authenticated_user_id] = lambda: "reader"
        app.dependency_overrides[get_session] = lambda: None
        app.dependency_overrides[get_blob_store] = lambda: None
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def test_all_formats_keep_bytes_security_headers_and_download_behavior(self):
        for extension, mime, content in _supported():
            for download in (None, "0", "1"):
                with self.subTest(extension=extension, download=download):
                    filename = f"Hướng dẫn #1.{extension}"
                    with patch("ruvie.api.documents.DocumentContentService.read",
                               return_value=DocumentContent(filename, mime, content)) as read:
                        response = self.client.get("/documents/format-document/content",
                                                   params={} if download is None else {"download": download})
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.content, content)
                    expected_type = "text/plain; charset=utf-8" if mime.startswith("text/") else mime
                    self.assertEqual(response.headers["content-type"], expected_type)
                    disposition = "attachment" if extension in ("docx", "xlsx", "pptx") or download == "1" else "inline"
                    self.assertEqual(response.headers["content-disposition"],
                                     f"{disposition}; filename*=UTF-8''{quote(filename, safe='')}")
                    for header, value in SECURITY_HEADERS.items():
                        self.assertEqual(response.headers[header], value)
                    read.assert_called_once_with("reader", "format-document")


class _RecordingEmbedder:
    def __init__(self):
        self.calls = []

    def embed(self, texts):
        self.calls.append(list(texts))
        return [[1.0] + [0.0] * 1023 for _ in texts]


class FormatWorkerUnitTests(unittest.TestCase):
    def _run(self, content, mime, chunk_size=800):
        self.session = MagicMock(spec=Session)
        self.document = Document(id="document", mime_type=mime, blob_uri="file:///private/format",
                                 embedding_model_id=PROFILE.model_id)
        self.job = IngestionJob(id="job", document_id="document", state=IngestionJobState.PENDING,
                                attempt_count=0)
        self.session.get.side_effect = lambda model, identity: {
            (Document, "document"): self.document, (IngestionJob, "job"): self.job,
        }[model, identity]
        self.session.scalars.return_value.all.return_value = []
        self.session.scalar.return_value = self.job
        blob = MagicMock(spec=BlobStore)
        blob.get.return_value = content
        self.embedder = _RecordingEmbedder()
        worker = DocumentIngestionWorker(self.session, blob, self.embedder, PROFILE,
                                         chunk_size=chunk_size, chunk_overlap=0)
        self.assertEqual(worker.run_next(), "job")
        return [call.args[0] for call in self.session.add.call_args_list]

    def test_new_formats_reach_ready_with_real_extraction_and_fake_embeddings(self):
        for extension, mime, content in _supported():
            if extension in ("pdf", "txt"):
                continue
            with self.subTest(extension=extension):
                chunks = self._run(content, mime)
                text, starts = TextExtractor().extract_with_pages(content, mime)
                self.assertEqual((self.job.state, self.job.error_code), (IngestionJobState.READY, None))
                self.assertEqual(self.job.attempt_count, 1)
                self.assertTrue(chunks)
                self.assertEqual([value for batch in self.embedder.calls for value in batch],
                                 [chunk.text for chunk in chunks])
                for chunk in chunks:
                    self.assertEqual(chunk.text, text[chunk.start_offset:chunk.end_offset])
                    self.assertEqual((chunk.page_start, chunk.page_end),
                                     chunk_pages(starts, chunk.start_offset, chunk.end_offset))

    def test_pptx_chunks_use_slide_numbers(self):
        chunks = self._run(_pptx(), PPTX_MIME_TYPE, chunk_size=11)
        self.assertEqual((chunks[0].page_start, chunks[-1].page_end), (1, 2))
        self.assertTrue(any(chunk.page_start < chunk.page_end for chunk in chunks))

    def test_over_5000_chunks_fails_before_embedding_or_writes(self):
        chunks = self._run(b"x" * 5001, "text/plain", chunk_size=1)
        self.assertEqual((self.job.state, self.job.error_code, self.job.attempt_count),
                         (IngestionJobState.FAILED, "document_too_long", 1))
        self.assertEqual(chunks, [])
        self.assertEqual(self.embedder.calls, [])

    def test_exact_chunk_limit_is_accepted(self):
        with patch("ruvie.services.documents.ingestion.MAX_CHUNKS_PER_DOCUMENT", 3):
            chunks = self._run(b"abc", "text/plain", chunk_size=1)
        self.assertEqual(self.job.state, IngestionJobState.READY)
        self.assertEqual(len(chunks), 3)

    def test_empty_workbook_fails_empty_content_without_embedding(self):
        chunks = self._run(_empty_xlsx(), XLSX_MIME_TYPE)
        self.assertEqual((self.job.state, self.job.error_code),
                         (IngestionJobState.FAILED, "empty_content"))
        self.assertEqual(chunks, [])
        self.assertEqual(self.embedder.calls, [])

    def test_slides_without_text_fail_empty_content_without_embedding(self):
        chunks = self._run(_empty_pptx(), PPTX_MIME_TYPE)
        self.assertEqual((self.job.state, self.job.error_code, self.job.attempt_count),
                         (IngestionJobState.FAILED, "empty_content", 1))
        self.assertEqual(chunks, [])
        self.assertEqual(self.embedder.calls, [])

    def test_unsafe_office_fails_invalid_document_without_embedding_or_chunks(self):
        for name, content, _ in _unsafe_office():
            with self.subTest(case=name):
                self.assertEqual(self._run(content, DOCX_MIME_TYPE), [])
                self.assertEqual((self.job.state, self.job.error_code),
                                 (IngestionJobState.FAILED, "invalid_document"))
                self.assertEqual(self.embedder.calls, [])

    def test_mime_mismatch_and_garbled_office_fail_without_retry(self):
        for content, mime in ((_docx(), XLSX_MIME_TYPE), (_package(), DOCX_MIME_TYPE)):
            with self.subTest(mime=mime):
                self.assertEqual(self._run(content, mime), [])
                self.assertEqual((self.job.state, self.job.error_code, self.job.attempt_count),
                                 (IngestionJobState.FAILED, "invalid_document", 1))
                self.assertEqual(self.embedder.calls, [])


class FormatDatabaseTests(unittest.TestCase):
    """Verify persistent format workflows using only the disposable PostgreSQL fixture."""

    @classmethod
    def setUpClass(cls):
        fixtures.F005007EndToEndTests.setUpClass()

    @classmethod
    def tearDownClass(cls):
        fixtures.F005007EndToEndTests.tearDownClass()

    def setUp(self):
        self.fixture = fixtures.F005007EndToEndTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.client = self.fixture.client
        self.factory = self.client.app.state.session_factory
        self.blob = self.client.app.state.blob_store
        with self.factory() as db:
            db.get(User, "alpha").system_role = "admin"
            db.commit()
        self.csrf, _ = self.fixture._login("alpha@example.test")

    def _upload(self, content, filename, target=None):
        with self.factory() as db:
            return DocumentUploadService(db, self.blob, PROFILE).upload(DocumentUploadRequest(
                "alpha", target or UploadTarget.company(), str(uuid4()), "Format guide", filename, content,
            )).document_id

    def _seed_stored(self, content, mime):
        document_id = str(uuid4())
        uri = self.blob.put(key=f"tests/{document_id}", content=content, mime_type=mime)
        with self.factory() as db:
            db.add(Document(
                id=document_id, scope="company", title="Stored document", original_filename="stored.docx",
                mime_type=mime, size_bytes=len(content), content_hash=sha256(content).hexdigest(),
                blob_uri=uri, uploaded_by_user_id="alpha", upload_request_id=str(uuid4()),
                embedding_model_id=PROFILE.model_id,
            ))
            db.flush()
            db.add(IngestionJob(id=str(uuid4()), document_id=document_id))
            db.commit()
        return document_id

    def _work(self, chunk_size=800):
        embedder = _RecordingEmbedder()
        with self.factory() as db:
            worker = DocumentIngestionWorker(db, self.blob, embedder, PROFILE,
                                             chunk_size=chunk_size, chunk_overlap=0,
                                             session_factory=self.factory)
            self.assertIsNotNone(worker.run_next())
            self.assertIsNone(worker.run_next())
        return embedder

    def _assert_ready(self, extension, mime, content):
        for target in (UploadTarget.company(), UploadTarget.project("project-alpha")):
            with self.subTest(scope=target.scope):
                document_id = self._upload(content, f"guide.{extension}", target)
                embedder = self._work(chunk_size=11)
                extracted, starts = TextExtractor().extract_with_pages(content, mime)
                with self.factory() as db:
                    document = db.get(Document, document_id)
                    self.assertEqual(document.mime_type, mime)
                    self.assertTrue(document.blob_uri.endswith(f".{extension}"))
                    self.assertEqual(self.blob.get(document.blob_uri), content)
                    job = db.scalar(select(IngestionJob).where(IngestionJob.document_id == document_id))
                    self.assertEqual((job.state, job.error_code, job.attempt_count),
                                     (IngestionJobState.READY, None, 1))
                    chunks = list(db.scalars(select(DocumentChunk).where(
                        DocumentChunk.document_id == document_id).order_by(DocumentChunk.ordinal)))
                    self.assertTrue(chunks)
                    self.assertEqual([value for batch in embedder.calls for value in batch],
                                     [chunk.text for chunk in chunks])
                    for ordinal, chunk in enumerate(chunks):
                        self.assertEqual(chunk.ordinal, ordinal)
                        self.assertEqual(chunk.text, extracted[chunk.start_offset:chunk.end_offset])
                        self.assertEqual((chunk.page_start, chunk.page_end),
                                         chunk_pages(starts, chunk.start_offset, chunk.end_offset))
                    if extension == "pptx":
                        self.assertEqual((chunks[0].page_start, chunks[-1].page_end), (1, 2))
                        self.assertTrue(any(chunk.page_start < chunk.page_end for chunk in chunks))

    def test_docx_upload_reaches_ready(self):
        self._assert_ready("docx", DOCX_MIME_TYPE, _docx())

    def test_xlsx_upload_reaches_ready(self):
        self._assert_ready("xlsx", XLSX_MIME_TYPE, _xlsx())

    def test_pptx_upload_reaches_ready_with_slide_citations(self):
        self._assert_ready("pptx", PPTX_MIME_TYPE, _pptx())

    def test_csv_upload_reaches_ready(self):
        self._assert_ready("csv", "text/csv", b"name,count\nWidget,12")

    def test_markdown_upload_reaches_ready(self):
        self._assert_ready("md", "text/markdown", b"# Guide\nInstall the application")

    def test_empty_xlsx_fails_without_embeddings_or_chunks(self):
        document_id = self._upload(_empty_xlsx(), "empty.xlsx")
        self.assertEqual(self._work().calls, [])
        with self.factory() as db:
            job = db.scalar(select(IngestionJob).where(IngestionJob.document_id == document_id))
            self.assertEqual((job.state, job.error_code, job.attempt_count),
                             (IngestionJobState.FAILED, "empty_content", 1))
            self.assertEqual(db.scalar(select(func.count()).select_from(DocumentChunk).where(
                DocumentChunk.document_id == document_id)), 0)

    def test_pptx_without_slide_text_fails_without_embeddings_or_chunks(self):
        document_id = self._upload(_empty_pptx(), "empty.pptx")
        self.assertEqual(self._work().calls, [])
        with self.factory() as db:
            job = db.scalar(select(IngestionJob).where(IngestionJob.document_id == document_id))
            self.assertEqual((job.state, job.error_code, job.attempt_count),
                             (IngestionJobState.FAILED, "empty_content", 1))
            self.assertEqual(db.scalar(select(func.count()).select_from(DocumentChunk).where(
                DocumentChunk.document_id == document_id)), 0)

    def test_over_5000_chunks_fails_permanently_without_embedding_or_chunks(self):
        document_id = self._upload(b"x" * 5001, "large.txt")
        self.assertEqual(self._work(chunk_size=1).calls, [])
        with self.factory() as db:
            job = db.scalar(select(IngestionJob).where(IngestionJob.document_id == document_id))
            self.assertEqual((job.state, job.error_code, job.attempt_count),
                             (IngestionJobState.FAILED, "document_too_long", 1))
            self.assertEqual(db.scalar(select(func.count()).select_from(DocumentChunk).where(
                DocumentChunk.document_id == document_id)), 0)
            job.updated_at = datetime(2000, 1, 1, tzinfo=timezone.utc)
            db.commit()
        with self.factory() as db:
            self.assertIsNone(DocumentIngestionWorker(db, self.blob, _RecordingEmbedder(), PROFILE).run_next())

    def test_unsafe_and_garbled_stored_office_fail_invalid_document(self):
        for name, content in (
            ("macro", _package(("word/vbaProject.bin", b"macro"))),
            ("doctype", _package(("word/document.xml", b'<!DOCTYPE x SYSTEM "file:///never-read"><x/>'))),
            ("garbled", _package()), ("mismatch", _xlsx()),
        ):
            with self.subTest(case=name):
                document_id = self._seed_stored(content, DOCX_MIME_TYPE)
                self.assertEqual(self._work().calls, [])
                with self.factory() as db:
                    job = db.scalar(select(IngestionJob).where(IngestionJob.document_id == document_id))
                    self.assertEqual((job.state, job.error_code, job.attempt_count),
                                     (IngestionJobState.FAILED, "invalid_document", 1))
                    self.assertEqual(db.scalar(select(func.count()).select_from(DocumentChunk).where(
                        DocumentChunk.document_id == document_id)), 0)

    def test_real_routes_ignore_client_type_and_serve_original_office_as_attachment(self):
        for extension, mime, content in _supported():
            with self.subTest(extension=extension):
                response = self.client.post(
                    "/admin/documents/company", data={"request_id": str(uuid4()), "title": "Guide"},
                    files={"file": (f"guide.{extension}", content, "image/png")},
                    headers={"Origin": fixtures.ORIGIN, "X-CSRF-Token": self.csrf},
                )
                self.assertEqual(response.status_code, 202, response.text)
                self.assertEqual(response.json()["document"]["mime_type"], mime)
                document_id = response.json()["document"]["document_id"]
                result = self.client.get(f"/documents/{document_id}/content")
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.content, content)
                self.assertEqual(result.headers["content-type"],
                                 "text/plain; charset=utf-8" if mime.startswith("text/") else mime)
                disposition = "attachment" if extension in ("docx", "xlsx", "pptx") else "inline"
                self.assertTrue(result.headers["content-disposition"].startswith(disposition + ";"))
                for header, value in SECURITY_HEADERS.items():
                    self.assertEqual(result.headers[header], value)

    def test_unsafe_route_uploads_leave_no_persistent_rows_or_blobs(self):
        for name, content, _ in _unsafe_office():
            with self.subTest(case=name):
                response = self.client.post(
                    "/admin/documents/company", data={"request_id": str(uuid4()), "title": "Unsafe"},
                    files={"file": ("innocent.docx", content, DOCX_MIME_TYPE)},
                    headers={"Origin": fixtures.ORIGIN, "X-CSRF-Token": self.csrf},
                )
                self.assertEqual(response.status_code, 422, response.text)
                self.assertEqual(response.json(), {"detail": {"code": "file_type_unsupported"}})
                self.assertEqual(response.headers["cache-control"], "no-store")
                with self.factory() as db:
                    for model in (Document, IngestionJob, DocumentChunk):
                        self.assertEqual(db.scalar(select(func.count()).select_from(model)), 0)
                root = Path(self.fixture.blob_directory.name)
                self.assertEqual([path for path in root.rglob("*") if path.is_file()], [])


if __name__ == "__main__":
    unittest.main()
