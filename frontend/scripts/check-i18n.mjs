#!/usr/bin/env node
/**
 * Fails when an interface string has no translation.
 *
 * Collects every literal passed to t(), N_() and the plural form of tp() in
 * src/, then checks each language file in src/i18n/locales/ has an entry for
 * it, and that the entry keeps the same {placeholders}. Runs in `npm run
 * build`, so a new string cannot reach a release in English only.
 *
 *   node scripts/check-i18n.mjs          check, exit 1 on any gap
 *   node scripts/check-i18n.mjs --keys   print the source strings as JSON
 *
 * Home.tsx is skipped: the marketing page is English and not wrapped.
 * Entries no longer used in the source are reported but do not fail.
 */
import { readFileSync, readdirSync, statSync } from 'fs';
import { join, dirname, relative } from 'path';
import { fileURLToPath } from 'url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', 'src');
const localeDir = join(root, 'i18n', 'locales');
const SKIP = new Set(['Home.tsx']);

function walk(dir, out = []) {
    for (const name of readdirSync(dir)) {
        const p = join(dir, name);
        if (statSync(p).isDirectory()) walk(p, out);
        else if (/\.(tsx?|jsx?)$/.test(name) && !SKIP.has(name)) out.push(p);
    }
    return out;
}

const LIT = String.raw`('(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")`;
const unquote = (lit) => Function(`"use strict"; return (${lit});`)();

const keys = new Map(); // string -> first file:line
const note = (text, file, src, index) => {
    if (!keys.has(text)) {
        const line = src.slice(0, index).split('\n').length;
        keys.set(text, `${relative(root, file)}:${line}`);
    }
};

for (const file of walk(root)) {
    if (file.startsWith(join(root, 'i18n'))) continue;
    const src = readFileSync(file, 'utf8');
    for (const m of src.matchAll(new RegExp(String.raw`(?<![\w.$])(?:t|N_)\(\s*${LIT}`, 'g'))) {
        note(unquote(m[1]), file, src, m.index);
    }
    // tp(count, 'one', 'other'): the English plural is the key.
    for (const m of src.matchAll(new RegExp(String.raw`(?<![\w.$])tp\([^'"]*?${LIT}\s*,\s*${LIT}`, 'g'))) {
        note(unquote(m[2]), file, src, m.index);
    }
}

if (process.argv.includes('--keys')) {
    console.log(JSON.stringify([...keys.keys()].sort(), null, 2));
    process.exit(0);
}

const placeholders = (s) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort().join(',');

let failures = 0;
const locales = readdirSync(localeDir).filter((f) => f.endsWith('.json'));
for (const name of locales) {
    const dict = JSON.parse(readFileSync(join(localeDir, name), 'utf8'));
    const missing = [];
    const broken = [];
    for (const [key, where] of keys) {
        const entry = dict[key];
        const forms = typeof entry === 'string' ? [entry]
            : entry && typeof entry === 'object' ? Object.values(entry) : [];
        if (!forms.length || forms.some((f) => typeof f !== 'string' || !f.trim())
            || (typeof entry === 'object' && !entry.other)) {
            missing.push(`  ${JSON.stringify(key)}  (${where})`);
            continue;
        }
        const want = placeholders(key);
        // A plural form may drop {count} ("one" in some languages reads "a"),
        // so only the other placeholders have to survive.
        const loose = (s) => placeholders(s).split(',').filter((p) => p && p !== 'count').join(',');
        const wantLoose = want.split(',').filter((p) => p && p !== 'count').join(',');
        for (const f of forms) {
            if (loose(f) !== wantLoose) broken.push(`  ${JSON.stringify(key)} -> ${JSON.stringify(f)}`);
        }
    }
    const stale = Object.keys(dict).filter((k) => !k.startsWith('_') && !keys.has(k));
    if (missing.length) {
        failures += missing.length;
        console.error(`${name}: ${missing.length} string(s) with no translation:\n${missing.join('\n')}`);
    }
    if (broken.length) {
        failures += broken.length;
        console.error(`${name}: ${broken.length} translation(s) with different {placeholders}:\n${broken.join('\n')}`);
    }
    if (stale.length) {
        console.warn(`${name}: ${stale.length} entr(ies) no longer used, safe to delete:\n  ${stale.map((s) => JSON.stringify(s)).join('\n  ')}`);
    }
}

if (failures) {
    console.error(`\ni18n check failed. Add the strings above to each file in src/i18n/locales/.`);
    process.exit(1);
}
console.log(`i18n check passed: ${keys.size} strings, ${locales.length} languages.`);
