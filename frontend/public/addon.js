// The browser helper for an add-on's own pages (docs/DEVELOPERS.md, Pages).
//
//     <script src="/theme.js"></script>   light or dark, like the app
//     <script src="/addon.js"></script>   gives the page `syntext`
//
// A convenience, not a fence: the page runs on Syntext's address as the person
// who is signed in, and the server checks what they may do on every call. What
// is here changes only by adding, like the Python toolbox (api/addon).
(() => {
  const params = new URLSearchParams(location.search);
  const [, plugin] = location.pathname.match(/^\/addons\/([^/]+)\//) || [];
  const workspace = Number(params.get('workspace')) || null;
  const FINAL = ['done', 'failed', 'stopped'];
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  // The same words the app sends (src/api.ts deviceHeader). `screen` is the
  // device's, so a page in a frame is not mistaken for a phone.
  const device = () => {
    const touch = matchMedia('(pointer: coarse)').matches;
    const short = Math.min(screen.width, screen.height);
    const kind = !touch ? 'desktop' : short < 600 ? 'phone' : 'tablet';
    const installed = matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
    return `kind=${kind}; installed=${installed ? 1 : 0}; width=${Math.round(innerWidth)}`;
  };

  const request = async (method, path, { query, body } = {}) => {
    // "mentions" is the add-on's own address; "/api/v1/..." is Syntext's.
    const url = new URL(path.startsWith('/') ? path : `/addons/${plugin}/api/${path}`, location.origin);
    if (url.origin !== location.origin) throw new Error('Only addresses on this Syntext.');
    for (const [key, value] of Object.entries(query || {})) {
      if (value !== undefined && value !== null) url.searchParams.set(key, value);
    }
    const response = await fetch(url, {
      method,
      headers: { 'X-Syntext-Device': device(), ...(body === undefined ? {} : { 'Content-Type': 'application/json' }) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const answer = await response.json().catch(() => null);
    if (!response.ok) {
      // Syntext's refusals are written for people, so a page can show them.
      const error = new Error(typeof answer?.detail === 'string' ? answer.detail : 'That did not work. Try again.');
      error.status = response.status;
      throw error;
    }
    return answer;
  };

  const here = (path) => {
    if (!workspace) throw new Error('Open this page from Syntext, so it knows your workspace.');
    return `/api/v1/workspaces/${workspace}/${path}`;
  };

  const ask = (name, inputs) => {
    const [addon, tool] = name.includes('.') ? name.split('.') : [plugin, name];
    return request('POST', here(`tools/${encodeURIComponent(addon)}/${encodeURIComponent(tool)}/runs`), { body: inputs });
  };

  const tools = {
    /** Start a tool. "sort" is this add-on's own; "other.sort" is another's. Returns the run's id. */
    async start(name, inputs = {}) {
      const { job_id: id } = await ask(name, inputs);
      if (!id) throw new Error(`${name} answers straight away. Use syntext.tools.run.`);
      return id;
    },
    get: (id) => request('GET', `/api/v1/addon-jobs/${encodeURIComponent(id)}`),
    stop: (id) => request('POST', `/api/v1/addon-jobs/${encodeURIComponent(id)}/stop`),
    /** Follow a run to its end. `onChange(run)` is called each time it moves. */
    async watch(id, onChange) {
      let last = '';
      for (let pause = 500, missed = 0; ; pause = Math.min(pause * 1.3, 3000)) {
        let run = null;
        try {
          run = await tools.get(id);
          missed = 0;
        } catch (error) {
          // A dropped connection is waited out; a refusal is not.
          if (error.status && error.status < 500 || ++missed > 20) throw error;
        }
        if (run) {
          const now = JSON.stringify([run.status, run.stopping, run.progress]);
          if (now !== last) { last = now; pause = 500; onChange?.(run); }
          if (FINAL.includes(run.status)) return run;
        }
        await wait(pause);
      }
    },
    /** Start a tool and wait for it. Gives the finished run; fails if it failed or was stopped.
        A quick tool's run also has `answer`: what its function returned. */
    async run(name, inputs = {}, onChange) {
      const { job_id: id, answer, text } = await ask(name, inputs);
      if (!id) return { status: 'done', answer, text, outputs: [] };
      const run = await tools.watch(id, onChange);
      if (run.status === 'done') return run;
      const error = new Error(run.error || (run.status === 'stopped' ? 'Stopped.' : 'That did not work. Try again.'));
      error.run = run;
      throw error;
    },
  };

  window.syntext = {
    workspace,
    /** The language of the app's menus, such as "fr". */
    language: params.get('language') || 'en',
    /** Whether the page is shown inside the app, rather than at its own address. */
    inApp: window.parent !== window,
    tools,
    documents: async () => (await request('GET', here('documents'))).documents,
    search: async (words, { file } = {}) => {
      here('search');
      return (await request('GET', '/api/v1/search', {
        query: { q: words, workspace_id: workspace, file_id: file, remember: false },
      })).results;
    },
    /** A link to a document, at a page. */
    documentLink: (id, page) => `/#/doc/${id}${page ? `/${page}` : ''}`,
    get: (path, query) => request('GET', path, { query }),
    post: (path, body = {}) => request('POST', path, { body }),
  };
  document.documentElement.lang = window.syntext.language;

  // A link out of the page would open inside the frame, where the rest of
  // Syntext refuses to be shown, so it opens in a tab of its own.
  addEventListener('click', (event) => {
    const link = event.target instanceof Element && event.target.closest('a[href]');
    if (link && !link.target && window.syntext.inApp && !link.pathname.startsWith(`/addons/${plugin}/`)) link.target = '_blank';
  }, true);
})();
