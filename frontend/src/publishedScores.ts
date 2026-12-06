// The scores the home page publishes. The numbers come from
// publishedScores.json, which api/evals/publish_scores.py writes from saved
// benchmark runs (the release gate record and the newest three-pass
// multilingual run). Never edit the numbers by hand: run the script.
// Only the words live here.

import scores from './publishedScores.json';

const REPO = 'https://github.com/Sarsue/SynTextAI/blob/master/api/evals';

const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
    'August', 'September', 'October', 'November', 'December'];

function longDate(iso: string): string {
    const [y, m, d] = iso.split('-').map(Number);
    return `${MONTHS[m - 1]} ${d}, ${y}`;
}

export const SCORES_MEASURED = {
    date: longDate(scores.measured.date),
    release: scores.measured.release,
};

export interface Suite {
    title: string;
    // Mean number of questions answered with the right page cited.
    rightPage: number;
    of: number;
    body: string;
    questionsUrl: string;
}

const WORDS = ['no', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve'];
const word = (n: number) => WORDS[n] ?? String(n);
const capital = (s: string) => s[0].toUpperCase() + s.slice(1);

const hvac = scores.suites['hvac_benchmark.yaml'];
const smb = scores.suites['citation_benchmark.yaml'];
const ml = scores.multilingual;

const declined = smb.refusals
    ? smb.refusalsDeclinedEveryPass
        ? ` ${capital(word(smb.refusals))} more questions are not covered by the documents, and it declined all ${word(smb.refusals)} every time.`
        : ` ${capital(word(smb.refusals))} more questions are not covered by the documents, and it did not always decline them.`
    : '';

export const SUITES: Suite[] = [
    {
        title: 'Service manuals',
        rightPage: hvac.rightPage,
        of: hvac.of,
        body: 'Technical questions on equipment manuals, full of tables and part numbers.',
        questionsUrl: `${REPO}/hvac_benchmark.yaml`,
    },
    {
        title: 'Small business guides',
        rightPage: smb.rightPage,
        of: smb.of,
        body: `Tax and employer guides.${declined}`,
        questionsUrl: `${REPO}/citation_benchmark.yaml`,
    },
    {
        title: `${capital(word(ml.languages.length))} languages`,
        rightPage: ml.sameLanguage.rightPage,
        of: ml.sameLanguage.of,
        body: `Official documents in ${word(ml.languages.length)} languages, asked in the language they are written in. Asked in a different language, about ${Math.round(ml.otherLanguage.rightPage)} of ${ml.otherLanguage.of}.`,
        questionsUrl: `${REPO}/multilingual_benchmark.yaml`,
    },
];

// Per asking language, best first. Includes the cross-language questions,
// which is why English is low: most English questions are about French,
// German or Chinese documents.
export const LANGUAGES: { name: string; rightPage: number; of: number }[] = ml.languages;

// Languages where it found the right page for none of the questions, named
// on the page rather than left for the reader to spot.
export const NOT_YET: string[] = ml.languages.filter(l => l.rightPage === 0).map(l => l.name);
