import assert from 'node:assert/strict';
import test from 'node:test';
import { readFile } from 'node:fs/promises';
import { loadState } from './state-loader.mjs';

const mod = await loadState('../src/lib/features/documents/company-documents-state.svelte.ts');

test('company document limits match the upload and title contracts', () => {
  assert.equal(mod.MAX_COMPANY_DOCUMENT_BYTES, 26_214_400);
  assert.equal(mod.MAX_COMPANY_DOCUMENT_TITLE_LENGTH, 500);
});

for (const [filename, expected] of [
  ['guide.pdf', 'guide'],
  ['a.b.pdf', 'a.b'],
  ['report', 'report'],
  ['.txt', '.txt'],
  ['Báo cáo.TXT', 'Báo cáo'],
]) {
  test(`suggestDocumentTitle(${JSON.stringify(filename)}) returns ${JSON.stringify(expected)}`, () => {
    assert.equal(mod.suggestDocumentTitle(filename), expected);
  });
}

for (const [filename, type, size, expected] of [
  ['x.pdf', 'application/pdf', 1, null],
  ['x.txt', 'text/plain', 1, null],
  ['x.TXT', '', 1, null],
  ['x.txt', 'text/plain; charset=utf-8', 1, null],
  ['X.PDF', 'APPLICATION/PDF', 1, null],
  ['x.docx', '', 1, 'file_type_unsupported'],
  ['x', '', 1, 'file_type_unsupported'],
  ['x.constructor', '', 1, 'file_type_unsupported'],
  ['x.pdf', 'text/plain', 1, 'file_type_unsupported'],
  ['x.txt', 'application/pdf', 1, 'file_type_unsupported'],
  ['x.pdf', 'application/pdf', 0, 'file_empty'],
  ['x.txt', 'text/plain', 0, 'file_empty'],
  ['x.pdf', 'application/pdf', 26_214_400, null],
  ['x.pdf', 'application/pdf', 26_214_401, 'file_too_large'],
  ['x.docx', '', 0, 'file_type_unsupported'],
]) {
  test(`validateUploadFile(${filename}, ${JSON.stringify(type)}, ${size} bytes) returns ${expected}`, () => {
    const file = new File(['x'], filename, { type });
    Object.defineProperty(file, 'size', { value: size });
    assert.equal(mod.validateUploadFile(file), expected);
  });
}

for (const [description, title, expected] of [
  ['empty title', '', 'title_required'],
  ['whitespace-only title', '   \n\t ', 'title_required'],
  ['500 ASCII characters', 'a'.repeat(500), null],
  ['501 ASCII characters', 'a'.repeat(501), 'title_too_long'],
  ['500 emoji code points', '😀'.repeat(500), null],
  ['501 emoji code points', '😀'.repeat(501), 'title_too_long'],
  ['500 characters surrounded by spaces', '  ' + 'a'.repeat(500) + '  ', null],
]) {
  test(`validateDocumentTitle accepts or rejects ${description}: ${expected}`, () => {
    assert.equal(mod.validateDocumentTitle(title), expected);
  });
}

function createDraftState(t) {
  const fetchSpy = t.mock.method(globalThis, 'fetch', () => {
    assert.fail('Upload draft methods must not call fetch');
  });
  const state = mod.createCompanyDocumentsState({ onexpired() {} });
  t.after(() => {
    state.dispose();
    assert.equal(fetchSpy.mock.callCount(), 0);
  });
  return state;
}

function draftFields(state) {
  return {
    uploadOpen: state.uploadOpen,
    draftFile: state.draftFile,
    draftTitle: state.draftTitle,
    draftTitleEdited: state.draftTitleEdited,
    fileError: state.fileError,
    titleError: state.titleError,
  };
}

const emptyDraft = {
  uploadOpen: false,
  draftFile: null,
  draftTitle: '',
  draftTitleEdited: false,
  fileError: null,
  titleError: null,
};

test('upload draft starts closed with no file, title or errors', (t) => {
  const state = createDraftState(t);
  assert.deepEqual(draftFields(state), emptyDraft);
});

test('closing and reopening upload retains the selected file and edited title', (t) => {
  const state = createDraftState(t);
  const file = new File(['guide'], 'guide.pdf', { type: 'application/pdf' });
  state.openUpload();
  assert.equal(state.uploadOpen, true);
  state.selectFiles([file]);
  state.setTitle('My guide');
  state.closeUpload();
  assert.equal(state.uploadOpen, false);
  assert.equal(state.draftFile, file);
  assert.equal(state.draftTitle, 'My guide');
  assert.equal(state.draftTitleEdited, true);
  state.openUpload();
  assert.equal(state.uploadOpen, true);
  assert.equal(state.draftFile, file);
  assert.equal(state.draftTitle, 'My guide');
  assert.equal(state.draftTitleEdited, true);
});

test('selecting a valid file stores it and suggests a title from its last extension', (t) => {
  const state = createDraftState(t);
  const file = new File(['guide'], 'Guide.v2.pdf', { type: 'application/pdf' });
  state.selectFiles([file]);
  assert.equal(state.draftFile, file);
  assert.equal(state.draftTitle, 'Guide.v2');
  assert.equal(state.draftTitleEdited, false);
  assert.equal(state.fileError, null);
});

test('selecting no files leaves both an empty and a populated draft unchanged', (t) => {
  const state = createDraftState(t);
  state.selectFiles([]);
  assert.deepEqual(draftFields(state), emptyDraft);
  const file = new File(['guide'], 'guide.pdf', { type: 'application/pdf' });
  state.openUpload();
  state.selectFiles([file]);
  state.setTitle('a'.repeat(501));
  state.validateDraft();
  state.selectFiles([new File(['unsupported'], 'x.docx')]);
  const before = draftFields(state);
  assert.equal(before.fileError, 'file_type_unsupported');
  assert.equal(before.titleError, 'title_too_long');
  state.selectFiles([]);
  assert.deepEqual(draftFields(state), before);
  assert.equal(state.draftFile, file);
});

for (const [description, rejectedFiles, expected] of [
  [
    'multiple files',
    () => [
      new File(['B'], 'B.pdf', { type: 'application/pdf' }),
      new File(['C'], 'C.pdf', { type: 'application/pdf' }),
    ],
    'file_multiple',
  ],
  ['an empty file', () => [new File([], 'x.txt', { type: 'text/plain' })], 'file_empty'],
  ['an unsupported file', () => [new File(['x'], 'x.docx')], 'file_type_unsupported'],
  [
    'an oversized file',
    () => {
      const file = new File(['x'], 'x.pdf', { type: 'application/pdf' });
      Object.defineProperty(file, 'size', { value: 26_214_401 });
      return [file];
    },
    'file_too_large',
  ],
]) {
  test(`selecting ${description} reports ${expected} and preserves the previous draft`, (t) => {
    const state = createDraftState(t);
    const file = new File(['A'], 'A.pdf', { type: 'application/pdf' });
    state.selectFiles([file]);
    state.selectFiles(rejectedFiles());
    assert.equal(state.fileError, expected);
    assert.equal(state.draftFile, file);
    assert.equal(state.draftTitle, 'A');
    assert.equal(state.draftTitleEdited, false);
  });
}

test('selecting a valid file clears a previous file error', (t) => {
  const state = createDraftState(t);
  state.selectFiles([new File(['x'], 'x.docx')]);
  assert.equal(state.fileError, 'file_type_unsupported');
  const file = new File(['guide'], 'guide.pdf', { type: 'application/pdf' });
  state.selectFiles([file]);
  assert.equal(state.fileError, null);
  assert.equal(state.draftFile, file);
  assert.equal(state.draftTitle, 'guide');
});

test('a replacement file updates an unedited suggested title', (t) => {
  const state = createDraftState(t);
  state.selectFiles([new File(['a'], 'a.pdf', { type: 'application/pdf' })]);
  assert.equal(state.draftTitle, 'a');
  state.selectFiles([new File(['b'], 'b.pdf', { type: 'application/pdf' })]);
  assert.equal(state.draftTitle, 'b');
  assert.equal(state.draftTitleEdited, false);
});

test('a replacement file keeps an edited title and replaces a whitespace-only title', (t) => {
  const state = createDraftState(t);
  state.selectFiles([new File(['a'], 'a.pdf', { type: 'application/pdf' })]);
  state.setTitle('My title');
  state.selectFiles([new File(['b'], 'b.pdf', { type: 'application/pdf' })]);
  assert.equal(state.draftTitle, 'My title');
  assert.equal(state.draftTitleEdited, true);
  state.setTitle('   ');
  state.selectFiles([new File(['c'], 'c.pdf', { type: 'application/pdf' })]);
  assert.equal(state.draftTitle, 'c');
  assert.equal(state.draftTitleEdited, false);
});

test('the same File object can be selected again after removal', (t) => {
  const state = createDraftState(t);
  const file = new File(['guide'], 'guide.pdf', { type: 'application/pdf' });
  state.selectFiles([file]);
  state.removeFile();
  assert.equal(state.draftFile, null);
  state.selectFiles([file]);
  assert.equal(state.draftFile, file);
  assert.equal(state.fileError, null);
});

test('removing a file clears its error and retains the title', (t) => {
  const state = createDraftState(t);
  state.selectFiles([new File(['guide'], 'guide.pdf', { type: 'application/pdf' })]);
  state.setTitle('My title');
  state.selectFiles([new File(['x'], 'x.docx')]);
  assert.equal(state.fileError, 'file_type_unsupported');
  state.removeFile();
  assert.equal(state.draftFile, null);
  assert.equal(state.fileError, null);
  assert.equal(state.draftTitle, 'My title');
  assert.equal(state.draftTitleEdited, true);
});

test('editing a title clears its validation error and marks it as edited', (t) => {
  const state = createDraftState(t);
  state.validateDraft();
  assert.equal(state.titleError, 'title_required');
  state.setTitle('Guide');
  assert.equal(state.draftTitle, 'Guide');
  assert.equal(state.draftTitleEdited, true);
  assert.equal(state.titleError, null);
});

test('validating an empty draft reports missing file and title together', (t) => {
  const state = createDraftState(t);
  assert.equal(state.validateDraft(), false);
  assert.equal(state.fileError, 'file_required');
  assert.equal(state.titleError, 'title_required');
});

test('draft validation rejects an overlong title and accepts a valid file and title', (t) => {
  const state = createDraftState(t);
  state.selectFiles([new File(['guide'], 'guide.pdf', { type: 'application/pdf' })]);
  state.setTitle('a'.repeat(501));
  assert.equal(state.validateDraft(), false);
  assert.equal(state.fileError, null);
  assert.equal(state.titleError, 'title_too_long');
  state.setTitle('Guide');
  assert.equal(state.validateDraft(), true);
  assert.equal(state.fileError, null);
  assert.equal(state.titleError, null);
});

test('dispose clears all draft fields and prevents subsequent draft changes', (t) => {
  const state = createDraftState(t);
  const file = new File(['guide'], 'guide.pdf', { type: 'application/pdf' });
  state.openUpload();
  state.selectFiles([file]);
  state.setTitle('a'.repeat(501));
  state.validateDraft();
  state.selectFiles([new File(['x'], 'x.docx')]);
  assert.equal(state.uploadOpen, true);
  assert.equal(state.draftFile, file);
  assert.equal(state.draftTitle, 'a'.repeat(501));
  assert.equal(state.draftTitleEdited, true);
  assert.equal(state.fileError, 'file_type_unsupported');
  assert.equal(state.titleError, 'title_too_long');
  state.dispose();
  assert.deepEqual(draftFields(state), emptyDraft);
  for (const action of [
    () => state.openUpload(),
    () => state.selectFiles([file]),
    () => state.setTitle('x'),
    () => state.removeFile(),
  ]) {
    action();
    assert.deepEqual(draftFields(state), emptyDraft);
  }
  assert.equal(state.validateDraft(), false);
  assert.deepEqual(draftFields(state), emptyDraft);
});

test('file selection and title suggestions never write browser storage', (t) => {
  const state = createDraftState(t);
  const storages = [globalThis.localStorage, globalThis.sessionStorage].filter(Boolean);
  if (storages.length === 0) {
    t.skip('Only the storage assertion is skipped: Node exposes no localStorage or sessionStorage');
    return;
  }
  const storageSpies = storages.map((storage) => t.mock.method(storage, 'setItem'));
  state.selectFiles([new File(['guide'], 'Guide.v2.pdf', { type: 'application/pdf' })]);
  state.selectFiles([new File(['a'], 'a.pdf', { type: 'application/pdf' })]);
  state.selectFiles([new File(['b'], 'b.pdf', { type: 'application/pdf' })]);
  state.selectFiles([new File(['a'], 'a.pdf', { type: 'application/pdf' })]);
  state.setTitle('My title');
  state.selectFiles([new File(['b'], 'b.pdf', { type: 'application/pdf' })]);
  state.setTitle('   ');
  state.selectFiles([new File(['c'], 'c.pdf', { type: 'application/pdf' })]);
  for (const spy of storageSpies) {
    assert.equal(spy.mock.callCount(), 0);
  }
});

const uploadCatalogs = Object.fromEntries(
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

for (const [locale, catalog] of Object.entries(uploadCatalogs)) {
  test(`${locale} translates every upload draft error code`, () => {
    const codes = [
      'file_required',
      'file_multiple',
      'file_empty',
      'file_too_large',
      'file_type_unsupported',
      'title_required',
      'title_too_long',
      'validation_error',
    ];
    for (const code of codes) {
      const key = 'documents.upload.errors.' + code;
      assert.equal(typeof catalog[key], 'string', `${locale}: ${key}`);
      assert.ok(catalog[key].trim(), `${locale}: ${key} must not be empty`);
    }
  });

  test(`${locale} translates the document scope and upload interface`, () => {
    const keys = [
      'documents.scopeNote',
      'documents.addDocument',
      'documents.emptyAdminHint',
      'documents.upload.dialogTitle',
      'documents.upload.scopeLabel',
      'documents.upload.scope',
      'documents.upload.file',
      'documents.upload.cancel',
      'documents.upload.drop',
      'documents.upload.support',
      'documents.upload.remove',
      'documents.upload.title',
      'documents.upload.submit',
    ];
    for (const key of keys) {
      assert.equal(typeof catalog[key], 'string', `${locale}: ${key}`);
      assert.ok(catalog[key].trim(), `${locale}: ${key} must not be empty`);
    }
    assert.equal(Object.hasOwn(catalog, 'documents.upload.choose'), false, locale);
  });

  test(`${locale} document translations contain no em dash`, () => {
    for (const [key, value] of Object.entries(catalog)) {
      if (!key.startsWith('documents.')) continue;
      assert.doesNotMatch(value, /\u2014/u, `${locale}: ${key}`);
    }
  });
}

for (const [key, expected] of [
  ['documents.upload.scope', 'Kho công ty - người dùng trong công ty có thể đọc'],
  ['documents.upload.submit', 'Tải lên kho'],
  ['documents.addDocument', 'Thêm tài liệu'],
]) {
  test(`vi-VN preserves the agreed wording for ${key}`, () => {
    assert.equal(uploadCatalogs['vi-VN'][key], expected);
  });
}
