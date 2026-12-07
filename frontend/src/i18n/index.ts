/**
 * Interface translation. Gettext style: the English text is the key.
 *
 *   const { t, tp } = useT();
 *   t('Save')                                  -> "Speichern"
 *   t('Answers will be in {language}.', { language })
 *   tp(count, '{count} member', '{count} members', { count })
 *
 * A string with no entry in the language file shows in English, so a missing
 * translation degrades to the source text, never to a blank or a key. The
 * check in scripts/check-i18n.mjs fails the build when a t() string has no
 * entry, so that fallback is a safety net and not the normal path.
 *
 * Plurals: the key is the English plural form. In a language file its value is
 * either one string (languages that do not inflect, like Chinese) or an object
 * keyed by Intl.PluralRules category ({ one, few, many, other }), which is what
 * Russian needs.
 *
 * The language is per browser: localStorage holds an explicit choice, and with
 * none the browser's own language decides. Answer language is a separate,
 * server-side setting (LanguageSetting.tsx).
 */
import { useSyncExternalStore } from 'react';

export type PluralEntry = Partial<Record<Intl.LDMLPluralRule, string>>;
export type Entry = string | PluralEntry;
export type Dictionary = Record<string, Entry>;

/** Native names, so a person who cannot read the current language can still find their own. */
export const LANGUAGES: { code: string; name: string }[] = [
    { code: 'en', name: 'English' },
    { code: 'zh', name: '中文（简体）' },
    { code: 'es', name: 'Español' },
    { code: 'fr', name: 'Français' },
    { code: 'pt', name: 'Português' },
    { code: 'de', name: 'Deutsch' },
    { code: 'it', name: 'Italiano' },
    { code: 'nl', name: 'Nederlands' },
    { code: 'ko', name: '한국어' },
    { code: 'vi', name: 'Tiếng Việt' },
    { code: 'ru', name: 'Русский' },
];

const STORAGE_KEY = 'syntext.interfaceLanguage';
const SUPPORTED = new Set(LANGUAGES.map((l) => l.code));

// One chunk per language, fetched only when chosen.
const loaders = import.meta.glob<{ default: Dictionary }>('./locales/*.json');

let current = 'en';
let dictionary: Dictionary = {};
let version = 0;
const listeners = new Set<() => void>();

function fromBrowser(): string {
    const candidates = typeof navigator !== 'undefined'
        ? (navigator.languages?.length ? navigator.languages : [navigator.language])
        : [];
    for (const tag of candidates) {
        const base = (tag || '').toLowerCase().split('-')[0];
        if (SUPPORTED.has(base)) return base;
    }
    return 'en';
}

/** The explicit choice, or '' when the interface follows the browser. */
export function getStoredLanguage(): string {
    try {
        const v = localStorage.getItem(STORAGE_KEY) || '';
        return SUPPORTED.has(v) ? v : '';
    } catch {
        return '';
    }
}

export function getLanguage(): string {
    return current;
}

async function load(code: string): Promise<Dictionary> {
    if (code === 'en') return {};
    const loader = loaders[`./locales/${code}.json`];
    if (!loader) return {};
    try {
        return (await loader()).default;
    } catch {
        return {};
    }
}

async function apply(code: string) {
    const next = await load(code);
    current = code;
    dictionary = next;
    version += 1;
    document.documentElement.lang = code === 'zh' ? 'zh-Hans' : code;
    listeners.forEach((l) => l());
}

/** Call once before the first render, so the first paint is already in the right language. */
export function initI18n(): Promise<void> {
    return apply(getStoredLanguage() || fromBrowser());
}

/** '' clears the choice and follows the browser again. */
export async function setInterfaceLanguage(code: string): Promise<void> {
    try {
        if (code) localStorage.setItem(STORAGE_KEY, code);
        else localStorage.removeItem(STORAGE_KEY);
    } catch {
        // Private mode: the choice lasts for this page only.
    }
    await apply(code || fromBrowser());
}

function fill(text: string, vars?: Record<string, string | number>): string {
    if (!vars) return text;
    return text.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? String(vars[k]) : m));
}

/**
 * Marks a string for translation without translating it yet, for module-level
 * tables read later through t(): `const LABELS = { wrong: N_('Wrong') }` and
 * then `t(LABELS[key])`. The check script collects N_() strings too.
 */
export const N_ = (text: string): string => text;

/** Translate `text`. Usable outside React too (toasts from callbacks). */

export function t(text: string, vars?: Record<string, string | number>): string {
    const entry = dictionary[text];
    const out = typeof entry === 'string' && entry ? entry : text;
    return fill(out, vars);
}

/** Translate a count-dependent phrase. `vars.count` defaults to `count`. */
export function tp(
    count: number,
    one: string,
    other: string,
    vars?: Record<string, string | number>,
): string {
    const all = { count, ...vars };
    const entry = dictionary[other];
    if (entry && typeof entry === 'object') {
        const rule = new Intl.PluralRules(current).select(count);
        const chosen = entry[rule] ?? entry.other;
        if (chosen) return fill(chosen, all);
    } else if (typeof entry === 'string' && entry) {
        return fill(entry, all);
    }
    return fill(count === 1 ? one : other, all);
}

function subscribe(l: () => void) {
    listeners.add(l);
    return () => listeners.delete(l);
}

/** Re-renders the calling component when the interface language changes. */
export function useT() {
    useSyncExternalStore(subscribe, () => version);
    return { t, tp, language: current };
}
