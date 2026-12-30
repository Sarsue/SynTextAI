export interface DocumentInfo {
    id: number;
    title: string;
    type: 'pdf' | 'image' | 'audio' | 'video' | 'text';
    path: string;
}

export interface User {
    uid: string;
    displayName: string | null;
    email: string | null;

}

export type ProcessingStatus =
  | 'uploaded'
  | 'extracting'
  | 'embedding'
  | 'storing'
  | 'processed'
  | 'failed';

export interface UploadedFile {
    id: number;
    file_name: string;
    file_url: string;
    created_at?: string;
    file_type: 'pdf' | 'image' | 'audio' | 'video' | 'text';
    status: ProcessingStatus; // Current processing state
    // The document that replaced this one. Set means this document has stopped
    // answering questions, so the list has to say so: otherwise it sits there
    // looking healthy and is never cited, with nothing explaining why.
    superseded_by_id?: number | null;
    /** Why it could not be read, when there is something plain to say. */
    problem?: string | null;
}

export interface KeyConcept {
    id: number;
    file_id: number;
    concept_title: string | null;
    concept_explanation: string | null;
    display_order: number | null;
    source_page_number: number | null;
    created_at: string;
    is_custom: boolean;
}

export interface Message {

    id: number;

    content: string;

    sender: 'user' | 'bot';

    timestamp: string;

    /**
     * This caller's own rating of this answer, or null if they have not rated
     * it. Replaces a `liked`/`disliked` pair that nothing ever rendered and
     * that the API never populated: it was read as `m.is_liked === 1` against
     * a field the server does not send, so it was permanently false.
     */
    feedback?: MessageFeedback | null;

    /**
     * How this answer was made, for the reader: which documents, what the
     * citation check found, how long it took. Built by the server
     * (api/agents/trace.py). Absent on questions and on answers older than
     * the multi-agent graph.
     */
    trace?: AnswerTrace | null;

}

/**
 * An answer while it is being made: the step it is on and the text written so
 * far. Unchecked: the final message replaces it. See api/agents/progress.py.
 */
export interface AnswerProgress {
    historyId: number;
    stage: 'searching' | 'reading' | 'writing' | 'checking' | string;
    /** What the step is about: the query being searched, the document being
     *  read, how many claims are being checked. */
    info: Record<string, number | string>;
    text: string;
    /** Seconds since the answer started, as of the latest step. */
    elapsed: number;
    /** When that step arrived here, so the clock can keep ticking locally. */
    receivedAt: number;
}

export interface AnswerTrace {
    path: 'single' | 'multi';
    documents: { name: string; answered: boolean }[];
    checked: { claims: number; confirmed: number; moved: number; unconfirmed: number } | null;
    seconds: number | null;
}

/** A chip from the thumbs-down form. The backend validates the set. */
export type FeedbackReason = 'wrong' | 'incomplete' | 'not_in_documents' | 'wrong_source';

export interface MessageFeedback {
    rating: 1 | -1;
    reason?: FeedbackReason | null;
    comment?: string | null;
}

export interface History {
    id: number;
    title: string;
    messages: Message[];
}

export interface Persona {
    id: number;
    name: string;
}

export interface PaginationState {
    page: number;
    pageSize: number;
    totalItems: number;
}