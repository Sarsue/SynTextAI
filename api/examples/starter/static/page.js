// The page signs in by itself: it shares Syntext's address, so the browser
// sends the same session. The address holds the workspace and the phrase.
const params = new URLSearchParams(location.search);
const workspace = params.get('workspace');
const plugin = location.pathname.split('/static/')[0]; // /addons/<your plug-in>
const form = document.getElementById('search');
const phrase = document.getElementById('phrase');
const status = document.getElementById('status');
const list = document.getElementById('documents');

async function search() {
    list.replaceChildren();
    if (!workspace) { status.textContent = 'Open this page from the tool, so it knows your workspace.'; return; }
    status.textContent = 'Looking';
    const query = new URLSearchParams({ phrase: phrase.value });
    const response = await fetch(`${plugin}/api/workspaces/${encodeURIComponent(workspace)}/mentions?${query}`).catch(() => null);
    if (!response || !response.ok) {
        status.textContent = response && response.status === 401
            ? 'Sign in to Syntext, then open this page again.'
            : 'That did not work. Try again.';
        return;
    }
    const found = await response.json();
    status.textContent = `Found in ${found.documents.length} of ${found.read} documents.`;
    for (const doc of found.documents) {
        // textContent, never innerHTML: what a document says must not run as code.
        const item = document.createElement('li');
        const link = document.createElement('a');
        link.href = `/#/doc/${doc.id}/${doc.page}`;
        link.textContent = doc.name;
        const count = document.createElement('span');
        count.textContent = doc.count;
        const text = document.createElement('p');
        text.dir = 'auto';
        text.textContent = doc.text;
        item.append(link, count, text);
        list.append(item);
    }
}

form.addEventListener('submit', (event) => { event.preventDefault(); search(); });
phrase.value = params.get('phrase') || '';
if (phrase.value) search();
