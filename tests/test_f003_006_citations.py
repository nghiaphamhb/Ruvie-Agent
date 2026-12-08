import sys
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "backend"))
from ruvie.services.documents.citation import CitationBuilder, public_citation

class CitationTests(unittest.TestCase):
    def test_stable_id_uses_immutable_document_and_chunk_ids(self) -> None:
        citation = CitationBuilder.build("document-1", "chunk-3", 3, 12, 42, 2, 4, "Guide", "a" * 64)
        self.assertEqual(citation.citation_id, "document-1:chunk-3")
        self.assertEqual((citation.start_offset, citation.page_start, citation.page_end), (12, 2, 4))
        self.assertFalse({"revision_id", "software", "software_version"} & set(citation.to_dict()))

    def test_stored_pre_be023_citation_is_returned_in_current_shape(self) -> None:
        stored = {
            "citation_id": "document-1:revision-1:chunk-3", "document_id": "document-1",
            "revision_id": "revision-1", "chunk_id": "chunk-3", "ordinal": 3, "start_offset": 12,
            "end_offset": 42, "title": "Guide", "source_hash": "a" * 64,
            "software": "Revit", "software_version": "2026",
        }
        self.assertEqual(public_citation(stored), {
            "citation_id": "document-1:chunk-3", "document_id": "document-1", "chunk_id": "chunk-3",
            "ordinal": 3, "start_offset": 12, "end_offset": 42, "page_start": None, "page_end": None,
            "title": "Guide", "source_hash": "a" * 64,
        })

if __name__ == "__main__": unittest.main()
