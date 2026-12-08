from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Citation:
    """Public source IDs, character offsets and hash; no private storage URI."""
    citation_id: str
    document_id: str
    revision_id: str
    chunk_id: str
    ordinal: int
    start_offset: int
    end_offset: int
    title: str
    source_hash: str
    software: str
    software_version: str

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


class CitationBuilder:
    @staticmethod
    def build(
        document_id: str,
        revision_id: str,
        chunk_id: str,
        ordinal: int,
        start_offset: int,
        end_offset: int,
        title: str,
        source_hash: str,
        software: str | None,
        software_version: str | None,
    ) -> Citation:
        """Build a stable document:revision:chunk citation ID with original source metadata.

        Company documents have no software metadata; it becomes an empty string so the
        citation keeps the string fields clients and stored chat history expect.
        """
        return Citation(
            f"{document_id}:{revision_id}:{chunk_id}", document_id, revision_id, chunk_id, ordinal,
            start_offset, end_offset, title, source_hash, software or "", software_version or "",
        )
