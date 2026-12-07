import React, { useEffect, useRef, useState } from 'react';
import { apiFetch } from '../api';
import { ThumbsUp, ThumbsDown } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { FeedbackReason, MessageFeedback } from './types';
import { useUserContext } from '../UserContext';
import { N_, useT } from '../i18n';

/**
 * Was this answer any good?
 *
 * WHY THIS EXISTS
 *
 * Every claim about answer quality is currently our own. The benchmark scores
 * 18-19 of 27, but those are 27 questions we wrote about documents we chose.
 * What a dental practice asks its own insurance PDFs is unknown, and so is
 * which of those answers were wrong. This is the only part of the product that
 * finds out.
 *
 * WHY A CHIP AND A COMMENT, NOT ONE OR THE OTHER
 *
 * The chip is countable, so "eleven of fourteen complaints were wrong_source"
 * is a sentence the report can produce. The comment is where the actual
 * diagnosis lives, because "cited the 2019 policy, we are on the 2024 one" is
 * something no fixed list would ever have contained. Neither replaces the
 * other.
 *
 * WHY THE FORM ONLY APPEARS ON THUMBS-DOWN
 *
 * Somebody happy with an answer is already reading the next thing. Asking them
 * to categorise their happiness costs the rating we just earned. A complaint is
 * the moment somebody is willing to spend ten seconds.
 */

const CHIPS: { value: FeedbackReason; label: string }[] = [
    { value: 'wrong', label: N_('Wrong answer') },
    { value: 'incomplete', label: N_('Incomplete') },
    { value: 'not_in_documents', label: N_('Not in my documents') },
    { value: 'wrong_source', label: N_('Cited the wrong place') },
];

// Matches MAX_FEEDBACK_COMMENT on the route, which rejects anything longer.
const MAX_COMMENT = 500;

interface AnswerFeedbackProps {
    messageId: number;
    feedback: MessageFeedback | null | undefined;
    onChange: (messageId: number, feedback: MessageFeedback | null) => void;
}

const AnswerFeedback: React.FC<AnswerFeedbackProps> = ({ messageId, feedback, onChange }) => {
    const { user, activeOrganizationId } = useUserContext();
    const { t } = useT();
    const [expanded, setExpanded] = useState(false);
    const [comment, setComment] = useState('');
    const [saving, setSaving] = useState(false);
    const formRef = useRef<HTMLDivElement>(null);

    const rating = feedback?.rating ?? null;

    // Show them what they already said. The box started empty every time, so
    // reopening a rating that carried a comment presented a blank field, and
    // saving from there replaced a real sentence with nothing. Seeded from the
    // stored value, which also survives a reload.
    useEffect(() => {
        setComment(feedback?.comment ?? '');
    }, [feedback?.comment]);

    // The answer being rated is usually the last one, so the form opens right
    // where the composer covers it: the chips showed and the comment box did
    // not, which reads as there being nothing more to say. Scroll it into view
    // instead of relying on the reader to find it.
    useEffect(() => {
        if (!expanded) return;
        const id = window.setTimeout(() => {
            formRef.current?.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
        }, 50);
        return () => window.clearTimeout(id);
    }, [expanded]);

    const send = async (next: MessageFeedback | null) => {
        if (!user) return;
        const previous = feedback ?? null;
        // Optimistic: a thumb that waits on a round trip feels broken, and
        // this is a throwaway gesture nobody will repeat if it stutters.
        onChange(messageId, next);
        setSaving(true);
        try {
            const query = activeOrganizationId ? `?organization_id=${activeOrganizationId}` : '';
            const url = `/api/v1/messages/${messageId}/feedback${query}`;
            const res = next === null
                ? await apiFetch(url, { method: 'DELETE',  })
                : await apiFetch(url, {
                    method: 'PUT',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(next),
                });
            if (!res.ok) throw new Error(String(res.status));
        } catch {
            // Put it back. Silently: a failed rating is not worth interrupting
            // somebody's work over, and the thumb returning to its old state
            // is itself the message.
            onChange(messageId, previous);
        } finally {
            setSaving(false);
        }
    };

    const press = (value: 1 | -1) => {
        if (rating === -1 && value === -1) {
            // Reopen what they already said, rather than deleting it.
            //
            // This used to clear on a second press, the usual toggle. It was
            // wrong here because a thumbs-down carries a chip and a comment
            // that are invisible once the form closes, so the only gesture
            // available for "let me see what I wrote" silently destroyed it.
            // Observed exactly that: a chip and a nineteen-character comment
            // saved, then wiped by the next press. Removing a rating is now a
            // deliberate button inside the form.
            setExpanded((open) => !open);
            return;
        }
        if (rating === value) {
            // Thumbs-up carries nothing, so pressing it again can still mean
            // "never mind" without losing anything.
            setExpanded(false);
            void send(null);
            return;
        }
        if (value === 1) {
            setExpanded(false);
            void send({ rating: 1 });
            return;
        }
        // Record the complaint immediately, then ask why. Somebody who clicks
        // away without picking a chip has still told us something.
        setExpanded(true);
        void send({ rating: -1 });
    };

    const chooseChip = (reason: FeedbackReason) => {
        // Pressing the selected chip again unsets it: a chip picked by mistake
        // should be removable without clearing the whole rating.
        const next = feedback?.reason === reason ? null : reason;
        void send({ rating: -1, reason: next, comment: comment.trim() || null });
    };

    const saveComment = () => {
        const trimmed = comment.trim();
        void send({ rating: -1, reason: feedback?.reason ?? null, comment: trimmed || null });
        setExpanded(false);
    };

    const removeRating = () => {
        setExpanded(false);
        setComment('');
        void send(null);
    };

    return (
        <div className="answer-feedback">
            <div className="answer-feedback-thumbs">
                <Button
                    variant="ghost"
                    size="icon-sm"
                    aria-label={t('Good answer')}
                    aria-pressed={rating === 1}
                    className={rating === 1 ? 'is-active' : ''}
                    disabled={saving}
                    onClick={() => press(1)}
                    title={t('Good answer')}
                >
                    {/* Filled, not tinted. The pressed state used
                        color: var(--primary), a token this app never defines,
                        so it fell back to #111 against a resting thumb of
                        rgb(28,31,35): eleven points of grey apart, which is no
                        signal at all. A filled shape reads at a glance in
                        either theme. */}
                    <ThumbsUp className="size-3.5" fill={rating === 1 ? 'currentColor' : 'none'} />
                </Button>
                <Button
                    variant="ghost"
                    size="icon-sm"
                    aria-label={t('Bad answer')}
                    aria-pressed={rating === -1}
                    className={rating === -1 ? 'is-active' : ''}
                    disabled={saving}
                    onClick={() => press(-1)}
                    title={t('Bad answer')}
                >
                    <ThumbsDown className="size-3.5" fill={rating === -1 ? 'currentColor' : 'none'} />
                </Button>
            </div>

            {expanded && rating === -1 && (
                <div className="answer-feedback-form" ref={formRef}>
                    <div className="answer-feedback-chips">
                        {CHIPS.map((chip) => (
                            <button
                                key={chip.value}
                                type="button"
                                className={`answer-feedback-chip ${feedback?.reason === chip.value ? 'is-selected' : ''}`}
                                aria-pressed={feedback?.reason === chip.value}
                                onClick={() => chooseChip(chip.value)}
                            >
                                {t(chip.label)}
                            </button>
                        ))}
                    </div>
                    <div className="answer-feedback-comment">
                        <input
                            type="text"
                            maxLength={MAX_COMMENT}
                            value={comment}
                            placeholder={t('What was wrong? (optional)')}
                            aria-label={t('What was wrong with this answer')}
                            onChange={(e) => setComment(e.target.value)}
                            onKeyDown={(e) => { if (e.key === 'Enter') saveComment(); }}
                        />
                        <Button variant="outline" size="sm" onClick={saveComment} disabled={saving}>
                            {t('Save')}
                        </Button>
                    </div>
                    {/* Deliberate, because the second press on the thumb now
                        reopens instead of deleting. Without this there would be
                        no way to take a rating back at all. */}
                    <button
                        type="button"
                        className="answer-feedback-remove"
                        onClick={removeRating}
                        disabled={saving}
                    >
                        {t('Remove rating')}

                    </button>
                </div>
            )}
        </div>
    );
};

export default AnswerFeedback;
