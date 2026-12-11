import assert from 'node:assert/strict';
import test from 'node:test';
import { createLocaleLoader } from '../src/lib/i18n/locale-loader.ts';

/** A translator stand-in that records which catalogs were added. */
function fakeTranslator(bundled = ['en-US']) {
  const catalogs = new Map(bundled.map((locale) => [locale, {}]));
  return {
    catalogs,
    hasCatalog: (locale) => catalogs.has(locale),
    addCatalog: (locale, catalog) => catalogs.set(locale, catalog),
  };
}

test('a bundled locale is ready without fetching', async () => {
  const translator = fakeTranslator();
  const ensureLocale = createLocaleLoader({
    ...translator,
    loaders: { 'en-US': () => assert.fail('English is bundled') },
  });
  assert.equal(await ensureLocale('en-US'), true);
});

test('concurrent requests share one fetch and add the catalog once', async () => {
  const translator = fakeTranslator();
  let calls = 0;
  let release;
  const ensureLocale = createLocaleLoader({
    ...translator,
    loaders: {
      'ru-RU': () => {
        calls++;
        return new Promise((resolve) => (release = () => resolve({ hello: 'Привет' })));
      },
    },
  });
  const first = ensureLocale('ru-RU');
  const second = ensureLocale('ru-RU');
  release();
  assert.deepEqual(await Promise.all([first, second]), [true, true]);
  assert.equal(calls, 1);
  assert.deepEqual(translator.catalogs.get('ru-RU'), { hello: 'Привет' });
  // Once added, the catalog is not fetched again.
  assert.equal(await ensureLocale('ru-RU'), true);
  assert.equal(calls, 1);
});

test('a failed fetch reports false, adds nothing and is retried on the next call', async () => {
  const translator = fakeTranslator();
  let calls = 0;
  const ensureLocale = createLocaleLoader({
    ...translator,
    loaders: {
      'vi-VN': async () => {
        calls++;
        if (calls === 1) throw new Error('offline');
        return { hello: 'Xin chào' };
      },
    },
  });
  assert.equal(await ensureLocale('vi-VN'), false);
  assert.equal(translator.catalogs.has('vi-VN'), false);
  assert.equal(await ensureLocale('vi-VN'), true);
  assert.equal(calls, 2);
});

test('a locale with no loader cannot load', async () => {
  const ensureLocale = createLocaleLoader({ ...fakeTranslator(), loaders: {} });
  assert.equal(await ensureLocale('ru-RU'), false);
});

test('the app starts in the resolved locale and fetches others on demand', async () => {
  const { initI18n, setLocale, i18n } = await import('../src/lib/i18n/index.ts');
  // Without a browser the resolver picks Vietnamese, which is fetched during init.
  await initI18n();
  let state;
  const off = i18n.subscribe((value) => (state = value));
  try {
    assert.equal(state.locale, 'vi-VN');
    assert.equal(state.t('auth.login'), 'Đăng nhập');
    assert.equal(await setLocale('ru-RU'), true);
    assert.equal(state.t('auth.login'), 'Войти');
    assert.equal(await setLocale('en-US'), true);
    assert.equal(state.t('auth.login'), 'Sign in');
    assert.equal(await setLocale('invalid'), false);
    assert.equal(state.locale, 'en-US');
    // The latest of two quick choices wins, even while the earlier one loads.
    const [first, second] = await Promise.all([setLocale('ru-RU'), setLocale('vi-VN')]);
    assert.deepEqual([first, second], [true, true]);
    assert.equal(state.locale, 'vi-VN');
  } finally {
    off();
    await setLocale('vi-VN');
  }
});
