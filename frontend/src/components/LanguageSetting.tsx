import React, { useEffect, useState } from 'react';
import { apiFetch } from '../api';
import { useToast } from '../contexts/ToastContext';

/**
 * The language your answers and written documents come back in.
 *
 * Personal: each person chooses their own. "Same as my question" (the default)
 * answers in whatever language you asked in. The server reads this setting for
 * every question, so nothing else in the app sends a language.
 */
const SAME_AS_QUESTION = '';

const LanguageSetting: React.FC = () => {
    const { addToast } = useToast();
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
            .catch(() => addToast('Could not load your language setting.', 'error'))
            .finally(() => setLoaded(true));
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
            addToast(value ? `Answers will be in ${value}.` : 'Answers will follow the language of your question.', 'success');
        } catch {
            setLanguage(previous);
            addToast('Could not save your language.', 'error');
        }
    };

    return (
        <div>
            <p className="text-sm text-muted-foreground mb-3">
                The language your answers and written documents come back in.
            </p>
            <select
                className="auth-input"
                value={language}
                disabled={!loaded}
                onChange={(e) => choose(e.target.value)}
                aria-label="Answer language"
            >
                <option value={SAME_AS_QUESTION}>Same as my question</option>
                {options.map((o) => (
                    <option key={o} value={o}>{o}</option>
                ))}
            </select>
            <p className="text-xs text-muted-foreground mt-2">
                How well each language is written depends on your AI model.
            </p>
        </div>
    );
};

export default LanguageSetting;
