import type { Locale } from './locale.ts';

/** One locale's flat catalog: message key to translated text. */
export type Translation = Record<string, string>;

/** Loads catalogs that are not in the main bundle; a locale without a loader cannot load. */
export type LocaleLoaders = Partial<Record<Locale, () => Promise<Translation>>>;

/**
 * Create the function that makes a locale's catalog available before it is used.
 *
 * Each catalog is fetched at most once at a time. A failed fetch is forgotten, so the
 * next call tries again (for example after the network returns).
 *
 * Args:
 *   hasCatalog: Whether the translator already holds the locale's catalog.
 *   addCatalog: Adds a fetched catalog to the translator.
 *   loaders: How to fetch each catalog that is not bundled.
 *
 * Returns:
 *   `ensureLocale(locale)`, resolving to `true` once the catalog is available and to
 *   `false` when it cannot be fetched. It never rejects.
 */
export function createLocaleLoader({
  hasCatalog,
  addCatalog,
  loaders,
}: {
  hasCatalog: (locale: Locale) => boolean;
  addCatalog: (locale: Locale, catalog: Translation) => void;
  loaders: LocaleLoaders;
}): (locale: Locale) => Promise<boolean> {
  const pending = new Map<Locale, Promise<boolean>>();
  return function ensureLocale(locale) {
    if (hasCatalog(locale)) return Promise.resolve(true);
    const load = loaders[locale];
    if (!load) return Promise.resolve(false);
    let request = pending.get(locale);
    if (!request) {
      request = load()
        .then(
          (catalog) => {
            addCatalog(locale, catalog);
            return true;
          },
          () => false,
        )
        .finally(() => pending.delete(locale));
      pending.set(locale, request);
    }
    return request;
  };
}
