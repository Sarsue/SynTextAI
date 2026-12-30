
import React, { useEffect, useState, useCallback, useRef } from 'react';
import { apiFetch, AuthUser } from '../api';
import { parseServerTime } from '../utils/serverTime';

import { useNavigate, useLocation } from 'react-router-dom';
import ConversationView from './ConversationView';
import InputArea from './InputArea';
import QuestionBox, { WordTool } from './QuestionBox';
import SearchResults, { SearchHit } from './SearchResults';
import HistoryView, { HistoryItem } from './HistoryView';
import { Message, History, MessageFeedback } from '../components/types';
import './ChatApp.css';
import { useT } from '../i18n';

import { useUserContext , ALL_WORKSPACES } from '../UserContext';
import { useToast } from '../contexts/ToastContext';
import KnowledgeBaseComponent from './KnowledgeBaseComponent';
import DraftsPanel from './DraftsPanel';
import ToolsPanel, { ADDON_JOB_EVENT } from './ToolsPanel';
import DraftView from './DraftView';
import FileViewerComponent from './FileViewerComponent';
import { Persona, UploadedFile } from './types';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Button } from '@/components/ui/button';
import useAnalytics from '../hooks/useAnalytics';
import { AnalyticsEvents, createEventProperties } from '../utils/analyticsEvents';
import { trackPageView, trackAction, trackError, getPosthog } from '../utils/analyticsQueue';
import { Navigate } from 'react-router-dom';
import { WebSocketMessage, FileStatusUpdatePayload } from '../types/websocketTypes';
import WebSocketStatusIndicator from './WebSocketStatusIndicator';


interface ChatAppProps {
    user: AuthUser | null;
    onLogout: () => void;
}

const ChatApp: React.FC<ChatAppProps> = ({ user: initialUser, onLogout }) => {
    const {
        user,
        setUser,
        darkMode,
        setDarkMode: setContextDarkMode,

        isPollingMessages,
        setIsPollingMessages,
        subscriptionStatus,
        setSubscriptionStatus,
        fetchSubscriptionStatus,
        subscriptionData,
        setSubscriptionData,
        socket,
        initializeWebSocket,
        disconnectWebSocket,
        files: userFiles, 
        setFiles: setContextFiles, 
        filePagination, 
        setFilePagination: setContextFilePagination, 
        isLoadingFiles,
        setIsLoadingFiles: setContextIsLoadingFiles, 
        fileError,
        setFileError: setContextFileError, 
        loadUserFiles, 
        deleteFileFromContext, // Added for centralized deletion
        pollFileStatus, // Trigger immediate status check after upload
        authLoading,
        incomingChatMessage,
        clearIncomingChatMessage,
        answerProgress,
        activeOrganizationId,
        orgContext,
        accessChangedAt,
        draftsChangedAt
    } = useUserContext();
    const { addToast } = useToast();
    const { t } = useT();

    const { webSocketStatus } = useUserContext();
    const { capture, identify } = useAnalytics();
    const location = useLocation();
    const prevPathRef = useRef('');
    
    // Track page views on route change
    useEffect(() => {
        if (location.pathname !== prevPathRef.current) {
            trackPageView(location.pathname);
            prevPathRef.current = location.pathname;
        }
    }, [location]);

    // Identify user when user is available
    useEffect(() => {
        if (user?.id) {
            identify(String(user.id), { email: user.email });
        }
    }, [user, identify]);

    const [histories, setHistories] = useState<{ [key: number]: History }>({});
    const [currentHistory, setCurrentHistory] = useState<number | null>(null);

    const [selectedFile, setSelectedFile] = useState<UploadedFile | null>(null);
    const [currentWorkspaceId, setCurrentWorkspaceId] = useState<number | null>(null);
    // A document SyntextAI wrote, open in the main area instead of the chat.
    // A document needs the width; a chat bubble is the wrong size for one, and
    // reading a three-page SOP in the message list is exactly the complaint
    // this feature exists to answer.
    const [openDraftId, setOpenDraftId] = useState<number | null>(null);
    const [draftsRefreshKey, setDraftsRefreshKey] = useState(0);
    const [useConversationForDraft, setUseConversationForDraft] = useState(false);
    const [writeElapsed, setWriteElapsed] = useState(0);
    // Write is a tool on the worker since 2026-12-12 (api/builtin/write.py):
    // the step it is on, and its job, so it can be stopped.
    const [writeStep, setWriteStep] = useState<string | null>(null);
    const writeJobRef = useRef<string | null>(null);

    // Leaving a conversation clears the offer to write from it, or the next
    // document would carry a history_id belonging to a chat nobody is looking
    // at any more.
    useEffect(() => {
        if (currentHistory === null) setUseConversationForDraft(false);
    }, [currentHistory]);

    const navigate = useNavigate();
    // Only offer the organization switcher to people who actually have a
    // choice, which is a small minority.
    const [hasMultipleOrganizations, setHasMultipleOrganizations] = useState(false);
    const [activeTab, setActiveTab] = useState("chat"); 
    const [isMobile, setIsMobile] = useState(window.innerWidth <= 768);
    const [isSending, setIsSending] = useState(false);
    // The open tool (ToolsPanel.tsx). Chat is open when you sign in, so asking
    // stays one step. Chat, Find and Write are drawn here; any other tool draws
    // its form and results into the stage.
    const [tool, setTool] = useState<{ key: string; title: string }>({ key: 'chat', title: '' });
    const [stage, setStage] = useState<HTMLDivElement | null>(null);
    const [bar, setBar] = useState<HTMLDivElement | null>(null);
    // History (HistoryView.tsx): the item on screen, a run to show in its tool,
    // and what the question box starts with. `n` gives the box a clean start.
    const [openedItem, setOpenedItem] = useState<HistoryItem | null>(null);
    const [box, setBox] = useState({ n: 0, text: '', focus: false });
    const [freshForm, setFreshForm] = useState(0);
    const [historyChanged, setHistoryChanged] = useState(0);
    const touchHistory = useCallback(() => setHistoryChanged(n => n + 1), []);
    const openTool = useCallback((key: string, title = '') => {
        setOpenDraftId(null);
        setOpenedItem(null);
        setBox(b => ({ n: b.n, text: '', focus: false }));
        setTool({ key, title });
        setActiveTab('chat');
    }, []);
    const [searchQuery, setSearchQuery] = useState('');
    const [searchResults, setSearchResults] = useState<SearchHit[]>([]);
    const [isSearching, setIsSearching] = useState(false);
    const [hasSearched, setHasSearched] = useState(false);
    const searchCount = useRef(0);
    // isSending only covers the POST, which returns as soon as the question is
    // queued. The answer arrives later over the websocket, so between those two
    // moments the UI had nothing to say and the app looked like it had simply
    // eaten the question. This tracks the wait itself, per conversation, so the
    // indicator appears in the thread the answer belongs to.
    const [awaitingReplyFor, setAwaitingReplyFor] = useState<number | null>(null);
    const awaitingTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

    // A websocket that drops leaves the browser waiting on an event that will
    // never come, which is how "Sending..." got stuck forever. Give the wait a
    // deadline and say so, rather than spinning indefinitely.
    const startAwaitingReply = useCallback((historyId: number) => {
        if (awaitingTimeoutRef.current) clearTimeout(awaitingTimeoutRef.current);
        setAwaitingReplyFor(historyId);
        awaitingTimeoutRef.current = setTimeout(() => {
            setAwaitingReplyFor(null);
            addToast(t('Still working on that answer. Refresh to see it once it lands.'), 'error');
        }, 180000);
    }, [addToast]);

    const stopAwaitingReply = useCallback(() => {
        if (awaitingTimeoutRef.current) {
            clearTimeout(awaitingTimeoutRef.current);
            awaitingTimeoutRef.current = null;
        }
        setAwaitingReplyFor(null);
    }, []);

    useEffect(() => () => {
        if (awaitingTimeoutRef.current) clearTimeout(awaitingTimeoutRef.current);
    }, []);

    // Placeholder chat handlers - implement actual logic as needed
    const handleSendMessage = async (messageContent: string, historyId: number | null, attachments?: File[]) => {
        // Asking a question means the answer is what they want to look at, and
        // the answer renders where the document is. Leaving the document open
        // sent the reply somewhere they could not see.
        setOpenDraftId(null);
        console.log('handleSendMessage called with:', { messageContent, historyId, attachments });
        trackAction('send_message', 'chat', historyId?.toString());
        setIsSending(true);
        setTimeout(() => {
            const newMessage: Message = {
                id: Date.now(), 
                sender: 'user',
                content: messageContent,
                timestamp: new Date().toISOString(),
                feedback: null,
            };
            const targetHistoryId = historyId || currentHistory || Date.now(); 
            setHistories(prev => ({
                ...prev,
                [targetHistoryId]: {
                    ...(prev[targetHistoryId] || { id: targetHistoryId, title: 'New Chat', messages: [] }),
                    messages: [...(prev[targetHistoryId]?.messages || []), newMessage]
                }
            }));
            setIsSending(false); 
        }, 1000);
        return true; 
    };

    // Render answers pushed over the websocket.
    //
    // The worker generates the answer, saves it, and notifies the API, which
    // relays it to the browser. Nothing consumed that event, so answers arrived
    // and were dropped: the conversation stayed empty even though the reply was
    // already in the database. This is the missing last hop.
    useEffect(() => {
        if (!incomingChatMessage) return;

        const targetHistoryId = incomingChatMessage.historyId ?? currentHistory;
        if (targetHistoryId == null) {
            clearIncomingChatMessage();
            return;
        }

        const botMessage: Message = {
            // The saved id when the server sent one. A Date.now() placeholder
            // cannot be rated, so thumbs only appeared after a reload.
            id: incomingChatMessage.messageId ?? Date.now(),
            sender: 'bot',
            content: incomingChatMessage.content,
            timestamp: new Date().toISOString(),
            feedback: null,
            trace: incomingChatMessage.trace,
        };

        setHistories(prev => {
            const open = prev[targetHistoryId];
            // A chat whose messages are not loaded gets them all when it is
            // opened. Adding only this one would make it look loaded, and the
            // question above the answer would be missing.
            if (!open?.messages?.length) return prev;
            return { ...prev, [targetHistoryId]: { ...open, messages: [...open.messages, botMessage] } };
        });
        touchHistory();
        setIsSending(false);
        stopAwaitingReply();
        clearIncomingChatMessage();
    }, [incomingChatMessage, currentHistory, clearIncomingChatMessage, stopAwaitingReply, touchHistory]);

    // Load the conversation list.
    //
    // fetchHistories was defined and never called: no effect, no invocation
    // anywhere. GET /histories was therefore never requested, and the History
    // tab was permanently empty no matter how many conversations existed.
    // Refetches on workspace change too: conversations belong to a workspace,
    // so switching workspace has to switch the thread list the same way it
    // switches the document list, or the sidebar offers threads whose citations
    // point at files this workspace cannot open.
    useEffect(() => {
        if (!user) return;
        fetchHistories();
        // The open conversation belongs to the workspace being left.
        setCurrentHistory(null);
        stopAwaitingReply();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [user, currentWorkspaceId, accessChangedAt]);

    // Load a conversation's messages when it is opened.
    //
    // The list endpoint returns a preview, not the messages, and the endpoint
    // that does return them was never called either, so selecting a past
    // conversation showed an empty thread.
    useEffect(() => {
        if (!user || currentHistory == null) return;
        if ((histories[currentHistory]?.messages?.length ?? 0) > 0) return;

        let cancelled = false;
        (async () => {
            try {
                const res = await callApiWithToken(
                    `api/v1/histories/messages?history_id=${encodeURIComponent(currentHistory)}` +
                        (activeOrganizationId != null
                            ? `&organization_id=${encodeURIComponent(activeOrganizationId)}`
                            : ''),
                    'GET'
                );
                if (!res?.ok || cancelled) return;
                const data = await res.json();
                if (!Array.isArray(data) || cancelled) return;
                setHistories(prev => ({
                    ...prev,
                    [currentHistory]: {
                        ...(prev[currentHistory] || { id: currentHistory, title: 'Chat', messages: [] }),
                        messages: data.map((m: any) => ({
                            id: m.id,
                            content: m.content,
                            sender: m.sender,
                            timestamp: m.timestamp,
                            feedback: m.feedback ?? null,
                        })),
                    },
                }));
            } catch (e) {
                console.error('Could not load messages for this conversation', e);
            }
        })();
        return () => { cancelled = true; };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [user, currentHistory]);

    const handleDeleteMessage = async (messageId: number, historyId: number) => {
        console.log('handleDeleteMessage called with:', { messageId, historyId });
        trackAction('delete_message', 'chat', historyId.toString());
        setHistories(prev => {
            const historyToUpdate = prev[historyId];
            if (!historyToUpdate) return prev;
            return {
                ...prev,
                [historyId]: {
                    ...historyToUpdate,
                    messages: historyToUpdate.messages.filter(msg => msg.id !== messageId)
                }
            };
        });
    };

    const handleRegenerateMessage = async (historyId: number) => {
        console.log('handleRegenerateMessage called for historyId:', historyId);
        trackAction('regenerate_message', 'chat', historyId.toString());
        const history = histories[historyId];
        if (history && history.messages.length > 0) {
            const lastUserMessage = [...history.messages].reverse().find(m => m.sender === 'user');
            if (lastUserMessage) {
                setIsSending(true);
                setHistories(prev => {
                    const currentMessages = prev[historyId]?.messages || [];
                    const lastAssistantIndex = currentMessages.map(m => m.sender).lastIndexOf('bot'); 
                    const messagesToKeep = lastAssistantIndex !== -1 && lastAssistantIndex === currentMessages.length -1 
                                           ? currentMessages.slice(0, lastAssistantIndex)
                                           : currentMessages;
                    return {
                        ...prev,
                        [historyId]: {
                            ...prev[historyId],
                            messages: messagesToKeep
                        }
                    };
                });
                await handleSendMessage(lastUserMessage.content, historyId);
            } else {
                addToast(t('No user message found to regenerate.'), 'warning');
            }
        } else {
            addToast(t('No messages in history to regenerate.'), 'warning');
        }
    };

    const SOCKET_RECONNECTION_ATTEMPTS = 5;
    const SOCKET_RECONNECTION_DELAY = 3000;
    const SOCKET_RECONNECTION_DELAY_MAX = 15000;

    useEffect(() => {
        const handleResize = () => {
            setIsMobile(window.innerWidth <= 768);
        };
        window.addEventListener("resize", handleResize);
        return () => window.removeEventListener("resize", handleResize);
    }, []);


    useEffect(() => {
        if (!user) return;
        let cancelled = false;
        (async () => {
            try {
                const res = await apiFetch('/api/v1/organizations', {
                    
                });
                if (!res.ok) return;
                const data = await res.json();
                if (!cancelled) setHasMultipleOrganizations((data.items || []).length > 1);
            } catch {
                // Not being able to tell just means the control stays hidden.
            }
        })();
        return () => { cancelled = true; };
    }, [user]);

    const handleSettingsClick = () => {
        trackAction(AnalyticsEvents.BUTTON_CLICK, 'navigation', 'settings_button');
        navigate('/settings');
    };

    const callApiWithToken = async (apiUrl: string, method: string, body?: any) => {
        if (!user) {
            console.error('User not available for callApiWithToken');
            addToast(t('Authentication session expired. Please refresh.'), 'error');
            return Promise.reject(new Error('User not available'));
        }
        // The session is the httpOnly cookie apiFetch sends automatically, so
        // there is no token to fetch and no 401-refresh to do.
        try {
            return await apiFetch(apiUrl, {
                method,
                body: (body && body instanceof FormData) ? body : (body ? JSON.stringify(body) : undefined),
            });
        } catch (error) {
            console.error('Unexpected error calling API:', error);
            addToast(t('Failed to communicate with the server.'), 'error');
            return Promise.reject(error);
        }
    };

    /**
     * Reflect a rating in the conversation the user is looking at.
     *
     * The control posts and reverts on failure; this only owns the displayed
     * state, so the two do not both try to be the source of truth.
     */
    const handleFeedbackChange = (messageId: number, feedback: MessageFeedback | null) => {
        if (currentHistory === null) return;
        setHistories(prev => {
            const history = prev[currentHistory];
            if (!history) return prev;
            return {
                ...prev,
                [currentHistory]: {
                    ...history,
                    messages: history.messages.map(m =>
                        m.id === messageId ? { ...m, feedback } : m
                    ),
                },
            };
        });
        if (feedback) {
            trackAction('answer_feedback', 'message', undefined, feedback.rating);
        }
    };

    const handleCopy = (message: Message) => {
        const textToCopy = message.content;
        trackAction('copy_message', 'message', undefined, textToCopy.length);
        navigator.clipboard.writeText(textToCopy)
            .then(() => { 
                if (import.meta.env.DEV) {
                    console.log('Text successfully copied to clipboard:', textToCopy);
                }
                capture(AnalyticsEvents.BUTTON_CLICK, {
                    action: 'copy_success',
                    content_length: textToCopy.length,
                    message_id: message.id,
                });
            })
            .catch((err) => { 
                console.error('Unable to copy text to clipboard:', err);
                trackError(err, { action: 'copy_message' });
            });
    };

    /**
     * Find, rather than ask.
     *
     * One request, answered directly: no conversation is created and no model
     * is called. The words are kept in your own History, the results are not.
     * That is why this returns in well under a second where an answer takes
     * ten. Scoped to the workspace being looked
     * at, the same as everything else on this screen.
     */
    const handleSearch = async (query: string, remember = true) => {
        // Same reason as sending a message: results render in the main area.
        setOpenDraftId(null);
        const trimmed = query.trim();
        if (!trimmed) return;

        // Opening two searches quickly must not show the first one's results
        // under the second one's words.
        const turn = ++searchCount.current;
        const current = () => turn === searchCount.current;
        setIsSearching(true);
        setSearchResults([]);
        setSearchQuery(trimmed);
        setHasSearched(true);
        capture(AnalyticsEvents.CHAT_MESSAGE_SENT, createEventProperties({
            message_length: trimmed.length,
            mode: 'search',
        }));

        try {
            const params = new URLSearchParams({ q: trimmed, ...(remember ? {} : { remember: 'false' }) });
            // Only when a real workspace is selected. currentWorkspaceId is a
            // number here; ALL_WORKSPACES is the sentinel used for the file
            // list, and the backend treats a missing workspace_id as "every
            // workspace this person can reach", which is the same thing.
            if (typeof currentWorkspaceId === 'number') {
                params.set('workspace_id', String(currentWorkspaceId));
            }
            const response = await callApiWithToken(`api/v1/search?${params.toString()}`, 'GET');
            if (!current()) return;
            if (!response.ok) {
                // A refusal is the answer here, not a crash: an unpaid
                // organization gets 402 and somebody who has run out of their
                // rate limit gets 429, and both deserve their own words.
                const detail = await response.json().catch(() => null);
                addToast(
                    detail?.detail || t('Could not search right now. Please try again.'),
                    'error',
                );
                setSearchResults([]);
                return;
            }
            const data = await response.json();
            if (!current()) return;
            setSearchResults(Array.isArray(data?.results) ? data.results : []);
            if (remember) touchHistory();
        } catch (error) {
            if (!current()) return;
            console.error('Search failed:', error);
            addToast(t('Could not search right now. Please try again.'), 'error');
            setSearchResults([]);
        } finally {
            if (current()) setIsSearching(false);
        }
    };

    /** Write a document from this workspace, and open it.
     *
     * Lives beside handleSearch because it is the same shape of act: a request
     * typed into the composer whose result fills the main area. The document is
     * NOT added to the knowledge base here and cannot answer anything until
     * somebody opens it, reads it and approves it.
     */
    const handleWriteDocument = async (prompt: string) => {
        if (!user) return;
        if (currentWorkspaceId === null) {
            addToast(t('Choose a workspace first.'), 'info');
            return;
        }
        setIsSending(true);
        setWriteElapsed(0);
        const started = Date.now();
        const tick = setInterval(
            () => setWriteElapsed(Math.round((Date.now() - started) / 1000)),
            1000,
        );
        try {
            const response = await apiFetch(`/api/v1/workspaces/${currentWorkspaceId}/tools/syntext/write/runs`, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    request: prompt,
                    // Only when asked for. Folding the conversation in by
                    // default would let an unrelated chat quietly steer a
                    // document somebody is about to hand to staff.
                    ...(useConversationForDraft && currentHistory !== null
                        ? { conversation: currentHistory }
                        : {}),
                }),
            });
            const data = await response.json();
            if (!response.ok) {
                addToast(
                    typeof data.detail === 'string' ? data.detail : t('Could not write that'),
                    'error',
                );
                return;
            }
            writeJobRef.current = data.job_id;
            touchHistory();
            const job = await waitForJob(data.job_id);
            if (job.status === 'done' && job.outputs?.length) {
                setDraftsRefreshKey(k => k + 1);
                setOpenDraftId(job.outputs[0].id);
            } else if (job.status === 'stopped') {
                addToast(t('Stopped. Nothing was saved.'), 'info');
            } else {
                addToast(job.error || t('Could not write that'), 'error');
            }
        } catch (error) {
            console.error('Error writing document:', error);
            addToast(t('Could not write that'), 'error');
        } finally {
            clearInterval(tick);
            writeJobRef.current = null;
            setWriteStep(null);
            setIsSending(false);
        }
    };

    /** Follow a tool's job to its end. Live updates arrive on the socket; a
     *  slow poll covers a socket that dropped, so a write never hangs. */
    const waitForJob = (jobId: string) => new Promise<{
        status: string; outputs?: { kind: string; id: number }[]; error?: string | null;
    }>((resolve) => {
        let finished = false;
        const finish = async () => {
            if (finished) return;
            const res = await apiFetch(`/api/v1/addon-jobs/${jobId}`).catch(() => null);
            const job = res?.ok ? await res.json() : null;
            if (!job || !['done', 'failed', 'stopped'].includes(job.status)) return;
            finished = true;
            window.removeEventListener(ADDON_JOB_EVENT, onUpdate);
            clearInterval(poll);
            resolve(job);
        };
        const onUpdate = (event: Event) => {
            const update = (event as CustomEvent).detail as { job_id: string; status: string; progress?: { message?: string } };
            if (update.job_id !== jobId) return;
            if (update.progress?.message) setWriteStep(update.progress.message);
            if (['done', 'failed', 'stopped'].includes(update.status)) finish();
        };
        window.addEventListener(ADDON_JOB_EVENT, onUpdate);
        const poll = setInterval(async () => {
            const res = await apiFetch(`/api/v1/addon-jobs/${jobId}`).catch(() => null);
            const job = res?.ok ? await res.json() : null;
            if (job?.progress?.message) setWriteStep(job.progress.message);
            if (job && ['done', 'failed', 'stopped'].includes(job.status)) finish();
        }, 3000);
    });

    const stopWriting = async () => {
        if (!writeJobRef.current) return;
        setWriteStep(t('Stopping'));
        await apiFetch(`/api/v1/addon-jobs/${writeJobRef.current}/stop`, { method: 'POST' }).catch(() => null);
    };

    // An upload runs on its own, not inside sending: a 45-minute recording
    // took minutes to reach the server and the message box sat on "Sending..."
    // the whole time (Osas, 2026-12-10). The file list and the toasts say when
    // it lands; the person can keep asking meanwhile.
    const uploadFiles = async (files: File[]) => {
        const names = files.map(f => f.name).join(', ');
        addToast(t('Uploading {name}. You can keep working.', { name: names }), 'info');
        const formData = new FormData();
        for (let i = 0; i < files.length; i++) {
            formData.append("files", files[i]);
        }
        try {
            const startTime = Date.now();
            // Upload into the workspace being looked at. Without this
            // the server fell back to the first workspace the uploader
            // can reach, so switching to another one and adding a
            // document filed it somewhere else: it never appeared in
            // the list, which filters by this same id, and it was
            // stored under the wrong workspace's folder.
            // No language: the server detects it from the text.
            const uploadWorkspaceParam = currentWorkspaceId != null
                ? `?workspace_id=${encodeURIComponent(currentWorkspaceId)}`
                : '';
            const fileDataResponse = await callApiWithToken(
                `api/v1/files${uploadWorkspaceParam}`,
                'POST',
                formData
            );
            
            const duration = Date.now() - startTime;
            
            if (fileDataResponse && fileDataResponse.ok) {
                const fileData = await fileDataResponse.json();
                
                capture(AnalyticsEvents.FILE_UPLOAD, {
                    success: true,
                    file_count: files.length,
                    file_types: files.map(file => file.type),
                    total_size: files.reduce((acc, file) => acc + file.size, 0),
                    upload_duration_ms: duration,
                });
                
                addToast(fileData.message, 'success'); 
                
                // Load files list; status updates will stream via WebSocket
                // Scoped to the workspace the file was uploaded into.
                // Reloading without it showed every document in the
                // organization, including other workspaces'.
                await loadUserFiles(1, filePagination.pageSize, currentWorkspaceId ?? ALL_WORKSPACES);
            } else {
                // Read the body once. A Response can only be consumed
                // once, so taking .text() here for analytics and then
                // .json() for the message left the second read throwing
                // and the reason permanently lost.
                const rawBody = fileDataResponse
                    ? await fileDataResponse.text().catch(() => '')
                    : '';

                capture(AnalyticsEvents.FILE_UPLOAD, {
                    success: false,
                    file_count: files.length,
                    error: rawBody || 'No response',
                    status: fileDataResponse?.status,
                });

                // Say why. A 403 here means they are not allowed to
                // upload, which 'please try again' invites them to do
                // forever.
                let detail: unknown = null;
                try {
                    detail = JSON.parse(rawBody)?.detail;
                } catch {
                    // Not JSON. The generic message below covers it.
                }
                addToast(
                    typeof detail === 'string'
                        ? detail
                        : t('File upload failed. Please try again.'),
                    'error',
                );
            }
        } catch (error) {
            // Track file upload error
            trackError(error as Error, {
                action: 'file_upload',
                file_count: files.length,
            });
            
            addToast(t('An error occurred during file upload. Please try again.'), 'error'); 
        }
    };

    const addLink = async (url: string): Promise<boolean> => {
        try {
            const where = currentWorkspaceId != null ? `?workspace_id=${encodeURIComponent(currentWorkspaceId)}` : '';
            const res = await apiFetch(`api/v1/files/link${where}`, { method: 'POST', body: JSON.stringify({ url }) });
            const body = await res.json().catch(() => null);
            if (!res.ok) {
                addToast(typeof body?.detail === 'string' ? t(body.detail) : t('Could not add the link.'), 'error');
                return false;
            }
            addToast(t('Added {name}.', { name: body?.files?.[0]?.file_name ?? url }), 'success');
            // Scoped to this workspace, or the list showed every workspace's documents.
            await loadUserFiles(1, filePagination.pageSize, currentWorkspaceId ?? ALL_WORKSPACES);
            return true;
        } catch {
            addToast(t('Could not add the link.'), 'error');
            return false;
        }
    };

    const handleSend = async (message: string) => {
        if (tool.key === 'find') {
            await handleSearch(message);
            return;
        }
        if (tool.key === 'write') {
            await handleWriteDocument(message);
            return;
        }
        setOpenDraftId(null);
        try {
            setIsSending(true);

            capture(AnalyticsEvents.CHAT_MESSAGE_SENT, createEventProperties({ message_length: message.length }));

            // Track message sending
            const messageStartTime = Date.now();
            try {
                await sendMessage(message);
                touchHistory();

                // Track successful message send
                capture(AnalyticsEvents.CHAT_MESSAGE_SENT, {
                    success: true,
                    message_length: message.length,
                    history_id: currentHistory,
                    response_time_ms: Date.now() - messageStartTime,
                });
            } catch (error) {
                // Track message send error
                capture(AnalyticsEvents.CHAT_MESSAGE_SENT, {
                    success: false,
                    error: (error as Error).message,
                    message_length: message.length,
                    history_id: currentHistory,
                });
                throw error; // Re-throw to be caught by the outer try-catch
            }
        } catch (error) {
            console.error('Error sending message:', error);
        } finally {
            // Always clear the sending state. It used to be cleared only on the
            // success and error paths, so a branch that silently did nothing,
            // such as a response missing the field the code guarded on, left the
            // composer stuck on "Sending..." with no error to show for it.
            setIsSending(false);
        }
    };

    const sendMessage = async (message: string) => {
        // One path, no silent dead ends.
        //
        // This used to branch on currentHistory, look the conversation up in
        // state, and only send if it was found, with no else. When an id was set
        // but its entry was missing from state, sending did nothing at all: no
        // request, no error, no state change, which is indistinguishable from
        // the feature being broken. The id is all that is needed to send, so the
        // lookup no longer gates anything.
        let historyId: number | null =
            currentHistory !== null && !isNaN(currentHistory) ? currentHistory : null;

        if (historyId === null) {
            // File the new conversation in the workspace it is being answered
            // from, so it appears here and only here.
            const workspaceParam = currentWorkspaceId != null
                ? `&workspace_id=${encodeURIComponent(currentWorkspaceId)}`
                : '';
            const createHistoryResponse = await callApiWithToken(
                `api/v1/histories?title=${encodeURIComponent(message || 'New Chat')}${workspaceParam}`,
                'POST'
            );
            const createHistoryData = createHistoryResponse?.ok
                ? await createHistoryResponse.json().catch(() => null)
                : null;
            if (!createHistoryData?.id) {
                addToast(t('Could not start a new conversation.'), 'error');
                return;
            }
            historyId = createHistoryData.id as number;
            const created = historyId as number;
            setHistories(prev => ({
                ...prev,
                [created]: { id: created, title: createHistoryData.title || message, messages: [] },
            }));
            setCurrentHistory(created);
        }

        const target = historyId as number;
        // The question goes in the body, never the URL. As a query parameter it
        // landed in the access log in full, and a URL travels further than a log
        // does: the reverse proxy, the CDN, the browser's own history, and the
        // Referer header sent to any third party the page talks to afterwards.
        // For a dental or legal practice the question is usually the most
        // sensitive string in the whole request.
        const response = await callApiWithToken('api/v1/messages', 'POST', {
            message,
            history_id: target,
            ...(currentWorkspaceId != null ? { workspace_id: currentWorkspaceId } : {}),
        });

        if (!response?.ok) {
            // A 422 says why in plain words, such as the privacy filter refusing
            // a card number (api/privacy.py check_words). Show that, not a
            // generic failure that leaves the person guessing.
            const reason = response?.status === 422
                ? await response.json().then(b => (typeof b?.detail === 'string' ? b.detail : null)).catch(() => null)
                : null;
            addToast(reason ? t(reason) : t('Could not send your message.'), 'error');
            return;
        }

        const payload = await response.json().catch(() => null);
        const returned: Message[] = Array.isArray(payload)
            ? payload
                // Tolerate entries that are not message objects instead of
                // throwing on them, which is how a response of bare ids used to
                // abort the entire send.
                .filter((m: any) => m && typeof m === 'object' && m.content != null)
                .map((m: any) => ({
                    id: m.id ?? Date.now(),
                    content: m.content,
                    sender: m.sender === 'bot' ? 'bot' : 'user',
                    // parseServerTime, because the API sends naive UTC and new Date()
                    // would read it as local, shifting every message by the
                    // viewer's own offset.
                    timestamp: (parseServerTime(m.timestamp) ?? new Date()).toISOString(),
                    feedback: m.feedback ?? null,
                }))
            : [];

        // Show the sent message even if the server echoed nothing usable, so the
        // conversation never looks like it swallowed the input.
        const toAppend: Message[] = returned.length > 0 ? returned : [{
            id: Date.now(),
            content: message,
            sender: 'user',
            timestamp: new Date().toISOString(),
            feedback: null,
        }];

        setHistories(prev => {
            const existing = prev[target] || { id: target, title: message, messages: [] };
            return { ...prev, [target]: { ...existing, messages: [...existing.messages, ...toAppend] } };
        });

        // The question is queued; the answer is on its way over the websocket.
        startAwaitingReply(target);
    };

    /** New, in whichever tool is open. A new chat is made by its first question
     *  (sendMessage), so pressing New twice leaves no empty chats behind. */
    const startNew = () => {
        trackAction('new_item', 'history', tool.key);
        openTool(tool.key, tool.title);
        setBox(b => ({ n: b.n + 1, text: '', focus: true }));
        if (tool.key === 'chat') {
            setCurrentHistory(null);
        } else if (tool.key === 'find') {
            searchCount.current++;
            setIsSearching(false);
            setSearchQuery('');
            setSearchResults([]);
            setHasSearched(false);
        } else if (tool.key !== 'write') {
            setFreshForm(n => n + 1);
        }
    };

    /** Open something from History in the tool that made it. */
    const openHistoryItem = (item: HistoryItem, title: string) => {
        trackAction('open_item', 'history', item.tool);
        const [made] = item.outputs;
        if (!item.offered) {
            // Its plug-in is gone, or it does not run on this device. What it
            // made can still be read.
            if (made?.kind === 'draft') { setOpenDraftId(made.id); setActiveTab('chat'); }
            else if (made) void openToolFile(made.id);
            else addToast(t('That tool is not available here.'), 'info');
            return;
        }
        openTool(item.tool, title);
        setOpenedItem(item);
        if (item.kind === 'chat') {
            setCurrentHistory(Number(item.id));
            return;
        }
        if (item.tool !== 'find' && item.tool !== 'write') return; // ToolsPanel shows the run.
        setBox(b => ({ n: b.n + 1, text: item.words || '', focus: false }));
        if (item.tool === 'find') void handleSearch(item.words || '', false);
        else if (made) setOpenDraftId(made.id);
        else if (item.status === 'done') addToast(t('That document is no longer here.'), 'info');
    };

    const onHistoryDeleted = (item: HistoryItem) => {
        trackAction('delete_item', 'history', item.tool);
        if (item.kind === 'chat') {
            const id = Number(item.id);
            setHistories(({ [id]: _gone, ...rest }) => rest);
            if (currentHistory === id) setCurrentHistory(null);
        }
        if (openedItem?.id === item.id) setOpenedItem(null);
    };

    const historiesAsked = useRef(0);
    const fetchHistories = async () => {
        // Only the newest request counts: a slower, older one may be for the
        // workspace just left.
        const asked = ++historiesAsked.current;
        try {
            // organization_id lets the backend scope conversations to the
            // workspaces this person can still see, the same answer that
            // governs documents. Without it a thread survives losing access to
            // the workspace it was held in.
            const params = new URLSearchParams();
            if (currentWorkspaceId != null) params.set('workspace_id', String(currentWorkspaceId));
            if (activeOrganizationId != null) params.set('organization_id', String(activeOrganizationId));
            const scope = params.toString() ? `?${params.toString()}` : '';
            const historiesResponse = await callApiWithToken(`api/v1/histories${scope}`, 'GET');
            if (!historiesResponse?.ok) {
                console.error('Failed to fetch chat histories:', historiesResponse?.status, historiesResponse?.statusText);
                return;
            }
            let jsonResponse;
            try {
                jsonResponse = await historiesResponse.json();
            } catch (error) {
                console.error('Error parsing JSON response:', error);
                return;
            }
            if (asked !== historiesAsked.current) return;
            if (!Array.isArray(jsonResponse)) {
                console.error('Invalid response format:', jsonResponse);
                return;
            }
            const histories: History[] = jsonResponse.map((historyData: any) => {
                const sortedMessages = (historyData.messages || []).sort((a: any, b: any) => a.id - b.id);
                return {
                    id: historyData.id,
                    title: historyData.title,
                    messages: sortedMessages.map((messageData: any) => ({
                        id: messageData.id,
                        content: messageData.content,
                        sender: messageData.sender,
                        timestamp: messageData.timestamp,
                        feedback: messageData.feedback ?? null,
                    })),
                };
            });

            const historiesObject: { [key: number]: History } = {};
            histories.forEach((history) => {
                historiesObject[history.id] = history;
            });
            // The list carries no messages. It is asked for twice as the page
            // opens, and a list landing after the open chat's messages used to
            // wipe them, leaving the chat blank (2026-12-12).
            setHistories(prev => {
                const next = { ...historiesObject };
                for (const id of Object.keys(next).map(Number)) {
                    if (!next[id].messages.length && prev[id]?.messages?.length) {
                        next[id] = { ...next[id], messages: prev[id].messages };
                    }
                }
                return next;
            });
            
            if (histories.length > 0) {
                // Keep the open chat if it still exists, otherwise open the
                // latest. Asked of the current state, not of the value from
                // when this request started, which may be gone by now.
                const latest = histories[histories.length - 1].id;
                setCurrentHistory(open => (open !== null && historiesObject[open] ? open : latest));
            } else {
                setCurrentHistory(null); // No histories, so no current history
            }
            console.log('Loaded Histories:', histories);
        } catch (error) {
            console.error('Error fetching chat histories:', error);
            addToast(t('Could not load chat histories.'), 'error');
        }
    };

    const handleLogout = async () => {
        try {
            trackAction('logout_click', 'authentication');
            const posthog = getPosthog();
            if (posthog?.flush) {
                await posthog.flush();
            }
            if (posthog?.reset) {
                posthog.reset();
            }
            capture(AnalyticsEvents.USER_LOGOUT, {
                user_id: user?.id,
                email: user?.email,
            });
            onLogout();
            setTimeout(() => {
                navigate('/');
            }, 200);
        } catch (error) {
            console.error('Error during logout:', error);
        }
        setSelectedFile(null);
    };

    const handleDeleteFile = useCallback(async (fileId: number) => {
        trackAction(AnalyticsEvents.FILE_DELETE_INITIATED, 'file_management', `file_id: ${fileId}`);
        try {
            await deleteFileFromContext(fileId, currentWorkspaceId ?? ALL_WORKSPACES);
            addToast(t('File deleted successfully!'), 'success');
        } catch (error) {
            addToast(t('Failed to delete file.'), 'error');
            console.error('Error deleting file:', error);
        }
    }, [deleteFileFromContext, addToast, currentWorkspaceId]);

    const handleFileClick = useCallback(async (file: UploadedFile) => {
        trackAction(AnalyticsEvents.FILE_VIEW_CLICKED, 'file_management', `file_id: ${file.id}, name: ${file.file_name}, type: ${file.file_type}`);
        // file_url identifies the document but does not grant access to it, so
        // the viewer needs a URL minted for this user, for this view.
        const response = await callApiWithToken(`api/v1/files/${file.id}/access-url`, 'GET');
        const data = response?.ok ? await response.json().catch(() => null) : null;
        if (!data?.url) {
            addToast(t('Could not open {name}.', { name: file.file_name }), 'error');
            return;
        }
        setSelectedFile({ ...file, file_url: data.url });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [setSelectedFile, addToast]);

    // A tool run made a file: open it like any other document. It may be newer
    // than the list on screen, so reload the list first when it is missing.
    const openToolFile = useCallback(async (fileId: number) => {
        let file = userFiles.find(f => f.id === fileId);
        if (!file) {
            const res = await apiFetch(`/api/v1/files?workspace_id=${currentWorkspaceId}&page=1&page_size=100`).catch(() => null);
            const items: UploadedFile[] = res?.ok ? (await res.json()).items || [] : [];
            file = items.find(f => f.id === fileId);
        }
        if (file) { setActiveTab('chat'); await handleFileClick(file); }
        else addToast(t('That file is no longer here.'), 'info');
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [userFiles, currentWorkspaceId, handleFileClick, addToast]);

    const onToolResults = useCallback((kinds: ('draft' | 'file')[]) => {
        if (kinds.includes('draft')) setDraftsRefreshKey(k => k + 1);
        if (kinds.includes('file')) loadUserFiles(1, filePagination.pageSize, currentWorkspaceId ?? ALL_WORKSPACES);
    }, [loadUserFiles, filePagination.pageSize, currentWorkspaceId]);

    const handleCloseFileViewer = () => {
                if (selectedFile) {
            trackAction(AnalyticsEvents.FILE_VIEW_CLOSED, 'file_management', `file_id: ${selectedFile.id}`);
        }
        setSelectedFile(null);
    };

    if (!user && authLoading) {
        return <div className="loading-container"><div className="spinner"></div><p>{t('Loading user session...')}</p></div>;
    }
    if (!user) {
        return <Navigate to="/login" replace />;
    }

    return (
        <div className={`chat-app-container ${darkMode ? 'dark-mode' : ''}`}>
            {isMobile && (
                <Tabs value={activeTab} onValueChange={setActiveTab} className="mobile-tabs">
                    <TabsList className="w-full">
                        <TabsTrigger value="knowledge">{t('Knowledge')}</TabsTrigger>
                        <TabsTrigger value="chat">{tool.title || t('Chat')}</TabsTrigger>
                        <TabsTrigger value="history">{t('History')}</TabsTrigger>
                    </TabsList>
                </Tabs>
            )}
            <div className="layout-container">
                <aside className={`sidebar-left knowledge-column ${activeTab === 'knowledge' ? 'active' : ''}`}>
                    <KnowledgeBaseComponent
                        // handleFileClick was defined and never passed: the list
                        // set the raw record straight into state, so its
                        // analytics never fired and, now, its URL would not be
                        // readable.
                        onFileClick={handleFileClick}
                        darkMode={darkMode}
                        onWorkspaceChange={setCurrentWorkspaceId}
                    >
                        {/* Managing documents is an organization permission. Not
                            allowed while the context loads: an owner sees the
                            box a moment late, and nobody else is offered an
                            action the server will refuse. */}
                        {orgContext?.can_manage_documents && (
                            <InputArea onFiles={files => void uploadFiles(files)} onLink={addLink}
                                disabled={typeof currentWorkspaceId !== 'number'} />
                        )}
                        <ToolsPanel
                            workspaceId={currentWorkspaceId}
                            active={tool.key}
                            onActivate={openTool}
                            canWrite={orgContext?.can_manage_documents ?? false}
                            stage={stage}
                            bar={bar}
                            files={userFiles}
                            onOpenDraft={(id) => { setOpenDraftId(id); setActiveTab('chat'); }}
                            onOpenFile={openToolFile}
                            onResults={onToolResults}
                            openedRun={openedItem?.kind === 'run' ? openedItem.id : null}
                            fresh={freshForm}
                            onStarted={touchHistory}
                        />
                    </KnowledgeBaseComponent>
                    <DraftsPanel
                        workspaceId={currentWorkspaceId}
                        onOpenDraft={(id) => { setOpenDraftId(id); setActiveTab('chat'); }}
                        onWrite={() => openTool('write', t('Write'))}
                        // Local actions bump draftsRefreshKey; the socket bumps
                        // draftsChangedAt when a colleague acts. Either reloads the list.
                        refreshKey={draftsRefreshKey + draftsChangedAt}
                    />
                    <div className="settings-button-container">
                        {/* Who am I, and where am I? Both matter once somebody
                            can belong to a company they do not own: an invited
                            member and the owner see the same screen otherwise,
                            and a shared machine makes it worse. */}
                        {user && (
                            <div className="signed-in-as">
                                <div className="signed-in-name" title={user.email || undefined}>
                                    {user.name || user.email}
                                </div>
                                {orgContext?.name && (
                                    <div className="signed-in-org">
                                        {orgContext.name}
                                        {orgContext.role && orgContext.role !== 'owner' && (
                                            /* The role, by its name. This said
                                               "can manage" and "read only",
                                               which described the same thing a
                                               third way: the chooser called it
                                               Member and the members list called
                                               it Can read only. One role should
                                               not have three names, least of all
                                               when the database, the capability
                                               table and the docs all agree on
                                               one. */
                                            <span className="signed-in-role">
                                                {' · '}
                                                {orgContext.role === 'admin' ? t('Admin') : t('Staff')}
                                            </span>
                                        )}
                                    </div>
                                )}
                            </div>
                        )}
                        <Button onClick={handleSettingsClick} variant="outline" className="w-full">
                            ⚙️ {t('Settings')}
                        </Button>
                        {/* Escape hatch for the rare person who belongs to more
                            than one company, so switching does not require
                            signing out. Hidden for everyone else. */}
                        {hasMultipleOrganizations && (
                            <Button
                                onClick={() => navigate('/select-organization')}
                                variant="ghost"
                                className="w-full"
                            >
                                {t('Switch organization')}
                            </Button>
                        )}
                    </div>
                </aside>

                <main className={`main-content-area chat-column ${activeTab === 'chat' ? 'active' : ''}`}>
                    <div ref={setBar} className="tool-bar" hidden={openDraftId !== null} />
                    {openDraftId !== null ? (
                        <DraftView
                            draftId={openDraftId}
                            onClose={() => setOpenDraftId(null)}
                            onIngested={() => {
                                // The draft is a real document now, so both
                                // lists are stale.
                                setDraftsRefreshKey(k => k + 1);
                                loadUserFiles(1, filePagination.pageSize, currentWorkspaceId ?? ALL_WORKSPACES);
                            }}
                            onDeleted={() => setDraftsRefreshKey(k => k + 1)}
                        />
                    ) : tool.key === 'find' ? (
                        <SearchResults
                            query={searchQuery}
                            results={searchResults}
                            isSearching={isSearching}
                            hasSearched={hasSearched}
                            files={userFiles}
                        />
                    ) : ['chat', 'write'].includes(tool.key) && (
                        <ConversationView
                            files={userFiles}
                            history={currentHistory !== null && histories[currentHistory] ? histories[currentHistory] : null}
                            awaitingReply={awaitingReplyFor !== null && awaitingReplyFor === currentHistory}
                            progress={currentHistory !== null ? answerProgress[currentHistory] : undefined}
                            onCopy={handleCopy}
                            onFeedbackChange={handleFeedbackChange}
                        />
                    )}
                    <div ref={setStage} className="tool-stage" hidden={openDraftId !== null || ['chat', 'find', 'write'].includes(tool.key)} />
                    {['chat', 'find', 'write'].includes(tool.key) && (
                        <QuestionBox
                            key={`${tool.key}-${box.n}`}
                            tool={tool.key as WordTool}
                            initialText={box.text}
                            autoFocus={box.focus}
                            onSend={handleSend}
                            isSending={isSending || isSearching}
                            useConversation={useConversationForDraft}
                            onUseConversationChange={setUseConversationForDraft}
                            hasConversation={currentHistory !== null}
                            elapsedSeconds={writeElapsed}
                            writeStep={writeStep}
                            onStopWriting={stopWriting}
                        />
                    )}
                </main>

                <aside className={`sidebar-right history-column ${activeTab === 'history' ? 'active' : ''}`}>
                    <div className="logout-button-container">
                        <Button onClick={handleLogout} variant="outline">{t('Logout')}</Button>
                        <WebSocketStatusIndicator />
                    </div>
                    <HistoryView
                        workspaceId={currentWorkspaceId}
                        tool={tool}
                        refreshKey={historyChanged}
                        selected={tool.key === 'chat'
                            ? (currentHistory !== null ? `chat:${currentHistory}` : null)
                            : (openedItem ? `${openedItem.kind}:${openedItem.id}` : null)}
                        onOpen={openHistoryItem}
                        onNew={startNew}
                        onDeleted={onHistoryDeleted}
                    />
                </aside>
            </div>

            {selectedFile && (
                <FileViewerComponent
                    file={selectedFile!}
                    onClose={handleCloseFileViewer}
                    darkMode={darkMode}
                    onError={(error) => console.error(`File ${selectedFile.id} processing error:`)}
                />
            )}
        </div>
    );
};

export default ChatApp;
