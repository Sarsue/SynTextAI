/**
 * The box you type in, for the three tools that take words: Chat, Find, Write.
 *
 * One component because they are one act (type, press the button) with a
 * different button. Which tool is open is chosen in the Knowledge Base section
 * (ToolsPanel.tsx). Files are added in the input area (InputArea.tsx).
 */
import React, { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { useT } from '../i18n';
import './InputArea.css';

export type WordTool = 'chat' | 'find' | 'write';

interface QuestionBoxProps {
    tool: WordTool;
    onSend: (text: string) => Promise<void>;
    isSending: boolean;
    /** What the box starts with: the words of a search or request opened from History. */
    initialText?: string;
    /** Put the cursor in the box, after New. */
    autoFocus?: boolean;
    /** Write only: hand the conversation to the document. Here rather than in a
     *  sidebar because it refers to the conversation on screen. */
    useConversation?: boolean;
    onUseConversationChange?: (value: boolean) => void;
    hasConversation?: boolean;
    /** Seconds the current write has been running, and the step it is on. */
    elapsedSeconds?: number;
    writeStep?: string | null;
    /** Stop the document being written. Anything it saved is removed. */
    onStopWriting?: () => void;
}

const QuestionBox: React.FC<QuestionBoxProps> = ({
    tool, onSend, isSending, initialText = '', autoFocus = false, useConversation = false, onUseConversationChange, hasConversation = false,
    elapsedSeconds = 0, writeStep = null, onStopWriting,
}) => {
    const { t } = useT();
    const [text, setText] = useState(initialText);
    const writing = tool === 'write';

    const words = {
        chat: { hint: t('Ask a question about your documents...'), label: t('Message input'),
                button: isSending ? t('Sending...') : t('Send'), action: t('Send message') },
        find: { hint: t('Find a passage in your documents...'), label: t('Search input'),
                button: isSending ? t('Searching...') : t('Find'), action: t('Search documents') },
        write: { hint: t('An onboarding checklist for a new hygienist, from our policies...'), label: t('Describe the document'),
                 // Writing takes tens of seconds, so the button says how long it has been going.
                 button: isSending ? t('Writing, {seconds}s', { seconds: elapsedSeconds }) : t('Write it'), action: t('Write the document') },
    }[tool];

    const send = async () => {
        if (!text.trim() || isSending) return;
        await onSend(text);
        // A search stays in the box: the usual next move is to change one word.
        if (tool !== 'find') setText('');
    };

    return (
        <div className="question-box">
            <Textarea
                className="composer-input"
                placeholder={words.hint}
                aria-label={words.label}
                autoFocus={autoFocus}
                value={text}
                disabled={isSending}
                onChange={e => setText(e.target.value)}
                onKeyDown={e => {
                    // isComposing: Enter that picks a Chinese or Korean character is not Send.
                    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                        e.preventDefault();
                        void send();
                    }
                }}
            />
            {writing && (
                <div className="composer-write-note">
                    {hasConversation && (
                        <label className="composer-use-conversation">
                            <input type="checkbox" checked={useConversation} disabled={isSending}
                                onChange={e => onUseConversationChange?.(e.target.checked)} />
                            {t('Use this conversation too')}
                        </label>
                    )}
                    <span>
                        {useConversation && hasConversation
                            ? t("Written from this workspace's documents and the conversation above.")
                            : t("Written from this workspace's documents only.")}
                        {' '}{t('It answers no questions until you add it to the knowledge base.')}
                    </span>
                </div>
            )}
            <div className="input-controls">
                {writing && isSending && onStopWriting && (
                    <span className="composer-write-status">
                        {writeStep && <span className="composer-write-step">{t(writeStep)}</span>}
                        <Button type="button" variant="outline" size="sm" onClick={onStopWriting}>{t('Stop')}</Button>
                    </span>
                )}
                <Button className="send-button" onClick={() => void send()} disabled={isSending || !text.trim()}
                    aria-label={words.action}>
                    {words.button}
                </Button>
            </div>
        </div>
    );
};

export default QuestionBox;
