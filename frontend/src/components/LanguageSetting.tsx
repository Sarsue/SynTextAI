import React, { useEffect, useState } from 'react';
import { apiFetch } from '../api';
import { useToast } from '../contexts/ToastContext';
import { LANGUAGES, getStoredLanguage, setInterfaceLanguage, useT } from '../i18n';

/**
 * The language your answers and written documents come back in.
 *
 * Personal: each person chooses their own. "Same as my question" (the default)
 * answers in whatever language you asked in. The server reads this setting for
 * every question, so nothing else in the app sends a language.
 */
const SAME_AS_QUESTION = '';

/* The server names languages in English ("Spanish"). Mapped to ISO codes so
   Intl.DisplayNames can name them in the interface language, which needs no
   entry in the translation files and covers all thirty. */
const ISO: Record<string, string> = {
    Arabic: 'ar', Chinese: 'zh', Czech: 'cs', Danish: 'da', Dutch: 'nl', English: 'en',
    Finnish: 'fi', French: 'fr', German: 'de', Greek: 'el', Hebrew: 'he', Hindi: 'hi',
    Hungarian: 'hu', Indonesian: 'id', Italian: 'it', Japanese: 'ja', Korean: 'ko',
    Norwegian: 'no', Polish: 'pl', Portuguese: 'pt', Romanian: 'ro', Russian: 'ru',
    Spanish: 'es', Swahili: 'sw', Swedish: 'sv', Thai: 'th', Turkish: 'tr',
    Ukrainian: 'uk', Vietnamese: 'vi', Yoruba: 'yo',
};

function displayName(english: string, uiLanguage: string): string {
    const code = ISO[english];
    if (!code) return english;
    try {
        return new Intl.DisplayNames([uiLanguage], { type: 'language' }).of(code) || english;
    } catch {
        return english;
    }
}

/** Which language the screens are in. Kept in this browser, not on the account. */
export const InterfaceLanguageSetting: React.FC = () => {
    const { t } = useT();
    const [choice, setChoice] = useState(getStoredLanguage());

    const choose = (value: string) => {
        setChoice(value);
        void setInterfaceLanguage(value);
    };

    return (
        <div>
            <p className="text-sm text-muted-foreground mb-3">
                {t('The language of menus, buttons and messages in this browser.')}
            </p>
            <select
                className="auth-input"
                value={choice}
                onChange={(e) => choose(e.target.value)}
                aria-label={t('Interface language')}
            >
                <option value="">{t('Same as my browser')}</option>
                {LANGUAGES.map((l) => (
                    <option key={l.code} value={l.code}>{l.name}</option>
                ))}
            </select>
        </div>
    );
};

const LanguageSetting: React.FC = () => {
    const { addToast } = useToast();
    const { t, language: uiLanguage } = useT();
    const [options, setOptions] = useState<string[]>([]);
    const [language, setLanguage] = useState<string>(SAME_AS_QUESTION);
    const [loaded, setLoaded] = useState(false);

    useEffect(() => {
        apiFetch('/api/v1/users/me/language')
            .then((res) => (res.ok ? res.json() : Promise.reject()))
            .then((data) => {
                setOptions(data.options || []);
                setLanguage(data.language || SAME_AS_QUESTION);
            })
            .catch(() => addToast(t('Could not load your language setting.'), 'error'))
            .finally(() => setLoaded(true));
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [addToast]);

    const choose = async (value: string) => {
        const previous = language;
        setLanguage(value);
        try {
            const res = await apiFetch('/api/v1/users/me/language', {
                method: 'PUT',
                body: JSON.stringify({ language: value || null }),
            });
            if (!res.ok) throw new Error();
            addToast(
                value
                    ? t('Answers will be in {language}.', { language: displayName(value, uiLanguage) })
                    : t('Answers will follow the language of your question.'),
                'success',
            );
        } catch {
            setLanguage(previous);
            addToast(t('Could not save your language.'), 'error');
        }
    };

    return (
        <div>
            <p className="text-sm text-muted-foreground mb-3">
                {t('The language your answers and written documents come back in.')}
            </p>
            <select
                className="auth-input"
                value={language}
                disabled={!loaded}
                onChange={(e) => choose(e.target.value)}
                aria-label={t('Answer language')}
            >
                <option value={SAME_AS_QUESTION}>{t('Same as my question')}</option>
                {options.map((o) => (
                    <option key={o} value={o}>{displayName(o, uiLanguage)}</option>
                ))}
            </select>
            <p className="text-xs text-muted-foreground mt-2">
                {t('How well each language is written depends on your AI model.')}
            </p>
        </div>
    );
};

export default LanguageSetting;
