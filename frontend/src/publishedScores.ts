// The scores and models the home page publishes, weak spots included
// (Osas, 2026-12-30: "scores and models used as part of copy").
//
// The answer scores come from publishedScores.json, which
// api/evals/publish_scores.py writes from saved benchmark runs. Never edit
// those by hand: run the script. The rest were measured once, by hand, and each
// is recorded in docs/ENGINEERING_OVERVIEW.md under the heading named beside it.
// README.md, "How well it answers", says the same.

import scores from './publishedScores.json';
import { N_ } from './i18n';

export interface Score {
    // How many were right, or only the share when that is all the run gave.
    right?: number;
    share?: number;
    of: number;
    title: string;
    body: string;
    // For {runs} in the body.
    runs?: number;
}

export const percent = (s: Score) => Math.round(s.share ?? (100 * (s.right ?? 0)) / s.of);

const hvac = scores.suites['hvac_benchmark.yaml'];
const smb = scores.suites['citation_benchmark.yaml'];
const ml = scores.multilingual;

// Never added into one overall score: a strong one must not hide a weak one.
export const SCORES: { group: string; scores: Score[] }[] = [
    {
        group: N_('Chat'),
        scores: [
            // "Search against a public benchmark": "right page in first 5".
            { share: 83.9, of: 1908, title: N_('Right page in the first five results'), body: N_('A public test: {of} questions about real European reports.') },
            { right: hvac.rightPage, of: hvac.of, runs: hvac.spread.length, title: N_('Right page cited, service manuals'), body: N_('Our own questions. Average of {runs} runs.') },
            { right: smb.rightPage, of: smb.of, runs: smb.spread.length, title: N_('Right page cited, small-business guides'), body: N_('Our own questions. Average of {runs} runs.') },
            { right: ml.rightPage, of: ml.of, runs: 3, title: N_('Right page cited, questions in 11 languages'), body: N_('Our own questions. Average of {runs} runs.') },
            // Same heading: 100 of its English questions.
            { right: 57, of: 100, title: N_('Hard questions answered correctly'), body: N_('From the public test, marked by another AI. Tables and charts are the weak spot.') },
        ],
    },
    {
        group: N_('Create'),
        scores: [
            // "Fill in a template".
            { right: 60, of: 65, title: N_('Template blanks handled correctly'), body: N_('Five Word templates. Four blanks were left empty, one answer was vague, and none was made up.') },
        ],
    },
    {
        group: N_('Change'),
        scores: [
            // "Translate a document", and "The translator is shared, and does pictures".
            { right: 49, of: 50, title: N_('Trade words translated correctly'), body: N_('Service manuals, into French. Our own word list.') },
            { right: 1037, of: 1037, title: N_('Table cells in place, every number the same'), body: N_('Nine manual pages, into French, Spanish and German.') },
        ],
    },
];

const PROVIDER = N_('At your AI provider, or on your own hardware');
const HERE = N_('On your server');

// The defaults: api/agents/models.py, api/query/retrieval.py,
// api/services/llm_service.py and speech/. Change one there, change it here.
export const MODELS: { job: string; models: string; where: string }[] = [
    { job: N_('Searching'), models: 'Qwen3-Embedding-0.6B, Qwen3-Reranker-4B', where: PROVIDER },
    { job: N_('Answering and writing'), models: 'gpt-oss-120b, gpt-oss-20b', where: PROVIDER },
    { job: N_('Translating and filling in templates'), models: 'Qwen3.8 Flash', where: PROVIDER },
    { job: N_('Reading pages and scans'), models: 'Docling, RapidOCR, Tesseract', where: HERE },
    { job: N_('Listening to recordings'), models: 'Whisper large-v3-turbo', where: HERE },
    { job: N_('Speaking in translated videos'), models: 'Supertonic 3', where: HERE },
];
