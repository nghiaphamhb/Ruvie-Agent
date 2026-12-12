"""Allow Office, CSV and Markdown documents and raise the document size limit to 100 MiB.

Only the check constraints change; stored documents are untouched. The downgrade stops
before changing anything while a document uses a format added here or is larger than
the old 25 MiB limit.
"""

from alembic import op


revision = "0024_document_formats_and_size"
down_revision = "0023_drop_audit_events"
branch_labels = None
depends_on = None

OLD_MAX_DOCUMENT_BYTES = 26_214_400
NEW_MAX_DOCUMENT_BYTES = 104_857_600
OLD_MIME_TYPES = ("application/pdf", "text/plain")
NEW_MIME_TYPES = OLD_MIME_TYPES + (
    "text/csv",
    "text/markdown",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
)


def _mime_type_check(mime_types: tuple[str, ...]) -> str:
    return "mime_type IN (" + ", ".join(f"'{mime_type}'" for mime_type in mime_types) + ")"


def _replace_constraints(mime_types: tuple[str, ...], max_bytes: int) -> None:
    op.drop_constraint("ck_documents_size", "documents", type_="check")
    op.drop_constraint("ck_documents_mime_type", "documents", type_="check")
    op.create_check_constraint("ck_documents_mime_type", "documents", _mime_type_check(mime_types))
    op.create_check_constraint(
        "ck_documents_size", "documents", f"size_bytes >= 0 AND size_bytes <= {max_bytes}"
    )


def upgrade() -> None:
    _replace_constraints(NEW_MIME_TYPES, NEW_MAX_DOCUMENT_BYTES)


def downgrade() -> None:
    op.execute(f"""
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM documents WHERE NOT ({_mime_type_check(OLD_MIME_TYPES)})) THEN
        RAISE EXCEPTION 'cannot downgrade: documents use formats added in 0024';
    END IF;
    IF EXISTS (SELECT 1 FROM documents WHERE size_bytes > {OLD_MAX_DOCUMENT_BYTES}) THEN
        RAISE EXCEPTION 'cannot downgrade: documents larger than 25 MiB exist';
    END IF;
END $$;
""")
    _replace_constraints(OLD_MIME_TYPES, OLD_MAX_DOCUMENT_BYTES)
