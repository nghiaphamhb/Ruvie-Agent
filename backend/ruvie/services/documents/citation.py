from dataclasses import asdict, dataclass, fields


@dataclass(frozen=True)
class Citation:
    """Public source IDs, character offsets, PDF pages and file hash; no private storage URI."""
    citation_id: str
    document_id: str
    chunk_id: str
    ordinal: int
    start_offset: int
    end_offset: int
    page_start: int | None
    page_end: int | None
    title: str
    source_hash: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


CITATION_FIELDS = frozenset(field.name for field in fields(Citation))


def citation_id(document_id: str, chunk_id: str) -> str:
    """Return the stable ``document:chunk`` citation ID."""
    return f"{document_id}:{chunk_id}"


def public_citation(stored: dict) -> dict[str, object]:
    """Return a stored citation in the current public shape.

    Chat history saved before BE023 holds a ``document:revision:chunk`` ID and the
    removed ``revision_id``/``software`` fields. The ID is rebuilt from the stored
    document and chunk, removed fields are dropped and missing page numbers are empty.
    """
    citation = {key: value for key, value in stored.items() if key in CITATION_FIELDS}
    citation["citation_id"] = citation_id(str(stored.get("document_id", "")), str(stored.get("chunk_id", "")))
    citation.setdefault("page_start", None)
    citation.setdefault("page_end", None)
    return citation


class CitationBuilder:
    @staticmethod
    def build(
        document_id: str,
        chunk_id: str,
        ordinal: int,
        start_offset: int,
        end_offset: int,
        page_start: int | None,
        page_end: int | None,
        title: str,
        source_hash: str,
    ) -> Citation:
        """Build a citation for one chunk with a stable ``document:chunk`` ID."""
        return Citation(
            citation_id(document_id, chunk_id), document_id, chunk_id, ordinal,
            start_offset, end_offset, page_start, page_end, title, source_hash,
        )
