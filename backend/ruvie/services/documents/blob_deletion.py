"""Delete stored files queued in ``blob_deletions`` after their documents were deleted or purged."""
from datetime import datetime, timedelta, timezone
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from ruvie.adapters.blob_storage import BlobStore
from ruvie.models import BlobDeletion

logger = logging.getLogger(__name__)

# Wait after the first failure; it doubles on every further failure up to the maximum.
FIRST_RETRY_DELAY = timedelta(minutes=1)
MAX_RETRY_DELAY = timedelta(hours=24)


def retry_delay(attempt_count: int) -> timedelta:
    """Return the wait after ``attempt_count`` failed attempts (1 minute, 2, 4, … at most 24 hours)."""
    return min(FIRST_RETRY_DELAY * (2 ** max(attempt_count - 1, 0)), MAX_RETRY_DELAY)


class BlobDeletionWorker:
    """Delete one queued blob per call; a failed deletion is retried later, never dropped.

    Deleting a file that is already gone counts as success, so a retry after a
    lost commit is safe. The storage URI is internal data and is never logged.
    """

    def __init__(self, session: Session, blob_store: BlobStore) -> None:
        self.session = session
        self.blob_store = blob_store

    def run_next(self) -> str | None:
        """Delete the next due blob and return its queue row ID, or ``None`` when nothing is due."""
        now = datetime.now(timezone.utc)
        row = self.session.scalar(
            select(BlobDeletion)
            .where(BlobDeletion.next_attempt_at <= now)
            .order_by(BlobDeletion.next_attempt_at, BlobDeletion.id)
            # Several workers may run; each row is handled by one of them at a time.
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if row is None:
            self.session.rollback()
            return None
        row_id = row.id
        try:
            self.blob_store.delete(row.blob_uri)
        except Exception as error:
            attempts = row.attempt_count + 1
            row.attempt_count = attempts
            row.last_error_code = "blob_delete_failed"
            row.next_attempt_at = now + retry_delay(attempts)
            self.session.commit()
            logger.warning("blob deletion %s failed (%s); attempt %d", row_id, type(error).__name__, attempts)
            return row_id
        self.session.delete(row)
        self.session.commit()
        return row_id
