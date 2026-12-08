export type Citation = {
  citation_id: string;
  document_id: string;
  revision_id: string;
  chunk_id: string;
  ordinal: number;
  start_offset: number;
  end_offset: number;
  title: string;
  source_hash: string;
  software: string;
  software_version: string;
};

export function isCitation(value: unknown): value is Citation {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  return (
    [
      'citation_id',
      'document_id',
      'revision_id',
      'chunk_id',
      'title',
      'source_hash',
      'software',
      'software_version',
    ].every((field) => typeof record[field] === 'string') &&
    ['ordinal', 'start_offset', 'end_offset'].every((field) => typeof record[field] === 'number')
  );
}
