import { createInstance } from 'i18next';
import { writable } from 'svelte/store';
// English ships in the main bundle: it is the fallback and always available. Vietnamese
// and Russian are separate chunks, fetched only when a user needs them.
import en from './locales/en-US/translation.json' with { type: 'json' };
import { createLocaleLoader, type LocaleLoaders, type Translation } from './locale-loader.ts';
import {
  isLocale,
  languages,
  resolveInitialLocale,
  LOCALE_STORAGE_KEY,
  type Locale,
} from './locale.ts';
import type { MessageKey, UiMessage } from './messages.ts';
export { languages, resolveInitialLocale, LOCALE_STORAGE_KEY };
export type { Locale, MessageKey, UiMessage };

export const translationOptions = {
  supportedLngs: languages.map((language) => language.code),
  fallbackLng: 'en-US',
  ns: 'translation',
  defaultNS: 'translation',
  keySeparator: false as const,
  returnEmptyString: false,
  interpolation: { escapeValue: false },
};
const instance = createInstance();
function snapshot(locale: Locale) {
  const number = (value: number) => new Intl.NumberFormat(locale).format(value);
  const t = (key: MessageKey, params: UiMessage['params'] = {}) =>
    String(
      instance.t(key, {
        ...params,
        ...(typeof params.count === 'number' ? { formattedCount: number(params.count) } : {}),
      }),
    );
  return {
    locale,
    t,
    number,
    message: (value: UiMessage | null) => (value ? t(value.key, value.params) : ''),
  };
}
const store = writable(snapshot('en-US'));
export const i18n = { subscribe: store.subscribe };
/** Port the legacy languageChanged store update; keep the DOM and store in agreement. */
function publish() {
  if (!isLocale(instance.language)) return;
  if (typeof document !== 'undefined') document.documentElement.lang = instance.language;
  store.set(snapshot(instance.language));
}
instance.on('languageChanged', publish);
/**
 * Fetch one catalog that is not bundled.
 *
 * The build emits each catalog as a JSON file and rewrites its URL. Catalogs are fetched,
 * not imported: a browser remembers a failed `import()` for the page's lifetime, while a
 * failed fetch can be retried. Node tests import this module directly, where the URL is
 * a local file that is read with a JSON import instead.
 */
async function fetchCatalog(url: URL): Promise<Translation> {
  if (url.protocol === 'file:') {
    return (await import(/* @vite-ignore */ url.href, { with: { type: 'json' } })).default;
  }
  const response = await fetch(url);
  if (!response.ok) throw new Error(`catalog_${response.status}`);
  return (await response.json()) as Translation;
}
const catalogLoaders: LocaleLoaders = {
  'vi-VN': () => fetchCatalog(new URL('./locales/vi-VN/translation.json', import.meta.url)),
  'ru-RU': () => fetchCatalog(new URL('./locales/ru-RU/translation.json', import.meta.url)),
};
const ensureLocale = createLocaleLoader({
  hasCatalog: (locale) => instance.hasResourceBundle(locale, 'translation'),
  addCatalog: (locale, catalog: Translation) =>
    instance.addResourceBundle(locale, 'translation', catalog),
  loaders: catalogLoaders,
});
let initialization: Promise<void> | undefined;
let selection = 0;
/**
 * Initialize translations once before mounting.
 *
 * Starts with the bundled English catalog, then fetches the chosen locale's catalog.
 * If that fetch fails the app starts in English; the saved choice is kept, so the next
 * visit tries again.
 */
export function initI18n(): Promise<void> {
  if (!initialization) {
    let saved: string | null = null;
    if (typeof window !== 'undefined') {
      try {
        saved = window.localStorage.getItem(LOCALE_STORAGE_KEY);
      } catch {
        /* Storage may be blocked. */
      }
    }
    const preferred =
      typeof window !== 'undefined' && typeof navigator !== 'undefined'
        ? navigator.languages?.length
          ? navigator.languages
          : [navigator.language]
        : [];
    const initial = resolveInitialLocale(saved, preferred);
    initialization = instance
      .init({
        ...translationOptions,
        lng: 'en-US',
        resources: { 'en-US': { translation: en } },
      })
      .then(async () => {
        if (initial !== 'en-US' && (await ensureLocale(initial))) {
          await instance.changeLanguage(initial);
        }
        publish();
      });
  }
  return initialization;
}
/**
 * Apply a manual language choice; it changes only UI state.
 *
 * Fetches the locale's catalog first when it is not loaded yet. The latest choice wins
 * races with initialization and with earlier choices still loading.
 *
 * Returns:
 *   `false` when the locale is unsupported or its catalog cannot be fetched; the current
 *   language and the saved choice then stay unchanged. `true` otherwise, including when a
 *   later choice replaced this one.
 */
export async function setLocale(locale: string): Promise<boolean> {
  if (!isLocale(locale)) return false;
  const current = ++selection;
  await initI18n();
  if (current !== selection) return true;
  if (!(await ensureLocale(locale))) return current !== selection;
  if (current !== selection) return true;
  await instance.changeLanguage(locale);
  if (typeof window !== 'undefined') {
    try {
      window.localStorage.setItem(LOCALE_STORAGE_KEY, locale);
    } catch {
      /* Keep the in-session choice. */
    }
  }
  return true;
}
/** Keep binary size thresholds and precision; localize only the displayed number. */
export function formatFileSize(bytes: number, locale: Locale): string {
  const divisor = bytes < 1024 ? 1 : bytes < 1024 * 1024 ? 1024 : 1024 * 1024;
  const precision = divisor === 1 ? 0 : 1;
  const number = new Intl.NumberFormat(locale, {
    minimumFractionDigits: precision,
    maximumFractionDigits: precision,
  }).format(bytes / divisor);
  return `${number} ${divisor === 1 ? 'B' : divisor === 1024 ? 'KiB' : 'MiB'}`;
}
