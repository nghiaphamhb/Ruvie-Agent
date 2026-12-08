export type Citation = {
  citation_id: string;
  document_id: string;
  chunk_id: string;
  ordinal: number;
  start_offset: number;
  end_offset: number;
  page_start: number | null;
  page_end: number | null;
  title: string;
  source_hash: string;
};

function isPage(value: unknown): boolean {
  return value === null || (typeof value === 'number' && Number.isInteger(value) && value >= 1);
}

export function isCitation(value: unknown): value is Citation {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  return (
    ['citation_id', 'document_id', 'chunk_id', 'title', 'source_hash'].every(
      (field) => typeof record[field] === 'string',
    ) &&
    ['ordinal', 'start_offset', 'end_offset'].every((field) => typeof record[field] === 'number') &&
    isPage(record.page_start) &&
    isPage(record.page_end)
  );
}

/** Return the cited PDF page or page range, e.g. `3` or `3–5`; null for text files. */
export function citationPages(citation: Citation): string | null {
  if (citation.page_start === null) return null;
  const end = citation.page_end ?? citation.page_start;
  return end === citation.page_start ? `${citation.page_start}` : `${citation.page_start}–${end}`;
}
