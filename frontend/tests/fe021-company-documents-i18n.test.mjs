import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';

const catalogs = Object.fromEntries(
  await Promise.all(
    ['vi-VN', 'en-US', 'ru-RU'].map(async (locale) => [
      locale,
      JSON.parse(
        await readFile(
          new URL(`../src/lib/i18n/locales/${locale}/translation.json`, import.meta.url),
          'utf8',
        ),
      ),
    ]),
  ),
);

test('FE021 catalogs have identical logical key sets in every supported locale', () => {
  // Mirror i18n.test.mjs, including all six i18next plural categories.
  const base = (key) => key.replace(/_(zero|one|two|few|many|other)$/, '');
  const logical = (data) => [...new Set(Object.keys(data).map(base))].sort();
  const english = logical(catalogs['en-US']);
  for (const locale of ['vi-VN', 'ru-RU']) {
    assert.deepEqual(logical(catalogs[locale]), english, `${locale} logical keys must match en-US`);
  }
});

test('all nineteen removed legacy upload keys are absent in every locale', () => {
  const removed = [
    'upload.eyebrow',
    'upload.heading',
    'upload.support',
    'upload.project',
    'upload.chooseProject',
    'upload.title',
    'upload.software',
    'upload.version',
    'upload.file',
    'upload.submit',
    'upload.uploading',
    'upload.continuing',
    'upload.refresh',
    'upload.refreshing',
    'upload.errors.upload',
    'upload.errors.refresh',
    'upload.errors.request',
    'upload.dialog',
    'upload.tooLarge',
  ];
  for (const [locale, catalog] of Object.entries(catalogs)) {
    for (const key of removed)
      assert.equal(Object.hasOwn(catalog, key), false, `${locale}: ${key}`);
  }
});

test('document literal and dynamic translation keys exist in every locale', async () => {
  const required = new Set([
    'citations.openDocument',
    'documents.columns.actions',
    'documents.actions.open',
    'documents.actions.download',
    'documents.actions.downloadShort',
    ...['pending', 'running', 'ready', 'failed'].map((status) => `upload.status.${status}`),
    ...['ready', 'failed'].map((status) => `documents.processing.${status}`),
    ...[
      'file_required',
      'file_multiple',
      'file_empty',
      'file_too_large',
      'file_type_unsupported',
      'title_required',
      'title_too_long',
      'validation_error',
      'upload_failed',
      'service_unavailable',
      'session_check',
    ].map((code) => `documents.upload.errors.${code}`),
  ]);
  for (const name of [
    'DocumentsView',
    'DocumentsTable',
    'LibraryTree',
    'DocumentUploadPanel',
    'DocumentUploadDialog',
  ]) {
    const source = await readFile(
      new URL(`../src/lib/features/documents/${name}.svelte`, import.meta.url),
      'utf8',
    );
    for (const [, key] of source.matchAll(
      /\.t\(\s*['"]((?:documents\.|upload\.status\.)[^'"]+)['"]/g,
    ))
      required.add(key);
  }
  for (const [locale, catalog] of Object.entries(catalogs)) {
    for (const key of required) {
      // A counted message is stored only as plural forms; `_other` exists in every locale.
      const value = catalog[key] ?? catalog[`${key}_other`];
      assert.equal(typeof value, 'string', `${locale}: ${key}`);
      assert.ok(value.trim(), `${locale}: ${key} must not be empty`);
    }
  }
});
