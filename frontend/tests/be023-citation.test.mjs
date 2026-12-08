import assert from 'node:assert/strict';
import test from 'node:test';

const { isCitation, citationPages } =
  await import('../src/lib/features/documents/citations/citation.ts');

const base = {
  citation_id: 'doc:chunk',
  document_id: 'doc',
  chunk_id: 'chunk',
  ordinal: 0,
  start_offset: 0,
  end_offset: 10,
  page_start: null,
  page_end: null,
  title: 'Guide',
  source_hash: 'a'.repeat(64),
};

test('isCitation accepts text citations and PDF page ranges', () => {
  assert.equal(isCitation(base), true);
  assert.equal(isCitation({ ...base, page_start: 1, page_end: 1 }), true);
  assert.equal(isCitation({ ...base, page_start: 3, page_end: 5 }), true);
});

test('isCitation rejects missing, fractional or non-positive pages and bad shapes', () => {
  const { page_start: _start, ...withoutPages } = base;
  for (const value of [
    withoutPages,
    { ...base, page_start: 0, page_end: 1 },
    { ...base, page_start: -1, page_end: 1 },
    { ...base, page_start: 1.5, page_end: 2 },
    { ...base, page_start: '1', page_end: 1 },
    { ...base, chunk_id: 7 },
    { ...base, ordinal: '0' },
    null,
    [],
    'doc:chunk',
  ]) {
    assert.equal(isCitation(value), false, JSON.stringify(value));
  }
});

test('citationPages formats one page, a range, or nothing for text', () => {
  assert.equal(citationPages(base), null);
  assert.equal(citationPages({ ...base, page_start: 4, page_end: 4 }), '4');
  assert.equal(citationPages({ ...base, page_start: 2, page_end: 5 }), '2–5');
  assert.equal(citationPages({ ...base, page_start: 2, page_end: null }), '2');
});
