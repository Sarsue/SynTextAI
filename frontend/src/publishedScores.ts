// The scores the home page publishes. Every number here is copied from a
// measured run under api/evals/results, never estimated, and the page links to
// the question sets so anyone can run them.
//
// Update this file on each release from the release gate record
// (api/evals/results/gate/<answer_path>.json, the one whose `commit` is the
// release) and from the latest multilingual answers run. Means are over three
// passes of the same questions; a run varies by a question or two on its own,
// which is why the spread is not hidden behind a single best run.

const REPO = 'https://github.com/Sarsue/SynTextAI/blob/master/api/evals';

export const SCORES_MEASURED = {
    date: 'December 6, 2026',
    release: '381e00c',
};

export interface Suite {
    title: string;
    // Mean number of questions answered with the right page cited.
    rightPage: number;
    of: number;
    body: string;
    questionsUrl: string;
}

export const SUITES: Suite[] = [
    {
        // Gate record for 381e00c, 2026-12-06: citations 18, 15, 16 of 20.
        title: 'Service manuals',
        rightPage: 16.3,
        of: 20,
        body: 'Technical questions on equipment manuals, full of tables and part numbers.',
        questionsUrl: `${REPO}/hvac_benchmark.yaml`,
    },
    {
        // Same gate record: citations 15, 14, 14 of the 27 answerable questions.
        // The 4 refusal questions were declined in all three passes.
        title: 'Small business guides',
        rightPage: 14.3,
        of: 27,
        body: 'Tax and employer guides. Four more questions are not covered by the documents, and it declined all four every time.',
        questionsUrl: `${REPO}/citation_benchmark.yaml`,
    },
    {
        // 20261206-090946-ml-answers.json: questions asked in the language of
        // the document they are about. 27.0 of 34 right page.
        title: 'Eleven languages',
        rightPage: 27,
        of: 34,
        body: 'Official documents in eleven languages, asked in the language they are written in. Asked in a different language, about 10 of 17.',
        questionsUrl: `${REPO}/multilingual_benchmark.yaml`,
    },
];

// Per language, from the same multilingual run: questions asked in that
// language, and the mean number answered with the right page. Includes the
// cross-language questions, which is why English is low: most English
// questions are about French, German or Chinese documents.
export const LANGUAGES: { name: string; rightPage: number; of: number }[] = [
    { name: 'Chinese', rightPage: 7.3, of: 8 },
    { name: 'Spanish', rightPage: 5.0, of: 6 },
    { name: 'Portuguese', rightPage: 4.0, of: 4 },
    { name: 'French', rightPage: 3.7, of: 5 },
    { name: 'Italian', rightPage: 3.3, of: 4 },
    { name: 'German', rightPage: 2.7, of: 4 },
    { name: 'Dutch', rightPage: 2.3, of: 4 },
    { name: 'Vietnamese', rightPage: 2.0, of: 2 },
    { name: 'English', rightPage: 5.3, of: 10 },
    { name: 'Russian', rightPage: 1.0, of: 2 },
    { name: 'Korean', rightPage: 0, of: 2 },
];
