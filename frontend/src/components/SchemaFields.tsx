/**
 * Draws a settings or form field from its JSON Schema.
 *
 * Step 6 (2026-12-12): behaviour is a setting, not code. A tool's form, a
 * tool's saved settings and Settings > Privacy are all declared on the server
 * as a schema with the same few field kinds (api/addon/tools.py), and drawn
 * here, so a new setting needs no new screen.
 */
import React from 'react';
import { useT } from '../i18n';

export type SchemaField = {
    type: 'string' | 'number' | 'integer' | 'boolean' | 'array';
    title?: string;
    description?: string;
    default?: unknown;
    enum?: string[];
    minimum?: number;
    maximum?: number;
    maxLength?: number;
    format?: 'document';
    accept?: string[];
    items?: { type: 'string'; maxLength?: number };
    maxItems?: number;
};

export type SchemaValues = Record<string, unknown>;

export interface SchemaDoc { id: number; file_name: string }

interface SchemaInputProps {
    id: string;
    field: SchemaField;
    value: unknown;
    onChange: (value: unknown) => void;
    disabled?: boolean;
    /** Documents a document field can pick from. */
    docs?: SchemaDoc[];
    /** Words for a choice's value, when the value is a code like "hide". */
    choiceLabel?: (value: string) => string;
}

/** One field's control. The label and the note around it are the caller's. */
export const SchemaInput: React.FC<SchemaInputProps> = ({ id, field: f, value, onChange, disabled = false, docs = [], choiceLabel }) => {
    const { t } = useT();
    if (f.type === 'array') {
        // One item per line. Callers drop blank lines when they send.
        const lines = Array.isArray(value) ? (value as string[]).join('\n') : '';
        return (
            <textarea id={id} rows={3} disabled={disabled} value={lines}
                onChange={e => {
                    const items = e.target.value.split('\n');
                    onChange(items.length === 1 && items[0] === '' ? [] : items);
                }} />
        );
    }
    if (f.format === 'document') {
        const accept = (f.accept || []).map(a => a.toLowerCase());
        const choices = docs.filter(d => !accept.length || accept.some(a => d.file_name.toLowerCase().endsWith(a)));
        return choices.length ? (
            <select id={id} disabled={disabled} value={String(value ?? '')}
                onChange={e => onChange(e.target.value ? Number(e.target.value) : undefined)}>
                <option value="">{t('Pick a document')}</option>
                {choices.map(d => <option key={d.id} value={d.id}>{d.file_name}</option>)}
            </select>
        ) : <p className="tools-note">{t('No documents of this type here yet.')}</p>;
    }
    if (f.enum) {
        return (
            <select id={id} disabled={disabled} value={String(value ?? '')} onChange={e => onChange(e.target.value || undefined)}>
                <option value="">{t('Choose')}</option>
                {f.enum.map(v => <option key={v} value={v}>{choiceLabel ? choiceLabel(v) : v}</option>)}
            </select>
        );
    }
    if (f.type === 'boolean') {
        return <input id={id} type="checkbox" disabled={disabled} checked={Boolean(value)} onChange={e => onChange(e.target.checked)} />;
    }
    if (f.type === 'number' || f.type === 'integer') {
        return (
            <input id={id} type="number" disabled={disabled} inputMode="decimal" min={f.minimum} max={f.maximum}
                step={f.type === 'integer' ? 1 : 'any'} value={value === undefined ? '' : String(value)}
                onChange={e => onChange(e.target.value === '' ? undefined : Number(e.target.value))} />
        );
    }
    return (
        <input id={id} type="text" disabled={disabled} maxLength={f.maxLength} value={String(value ?? '')}
            onChange={e => onChange(e.target.value)} />
    );
};

/** Values as they are sent: list fields without their blank lines. */
export function cleanValues(values: SchemaValues): SchemaValues {
    const out: SchemaValues = {};
    Object.entries(values).forEach(([key, v]) => {
        out[key] = Array.isArray(v) ? v.map(x => String(x).trim()).filter(Boolean) : v;
    });
    return out;
}
