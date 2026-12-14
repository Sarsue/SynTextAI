// `syntext` comes from /addon.js. It knows the workspace, and calls the server as
// the person who is signed in.
const form = document.getElementById('search');
const phrase = document.getElementById('phrase');
const status = document.getElementById('status');
const list = document.getElementById('documents');

async function search() {
    list.replaceChildren();
    status.textContent = 'Looking';
    try {
        // The plug-in's own address: `everywhere` in __init__.py.
        const found = await syntext.get(`workspaces/${syntext.workspace}/mentions`, { phrase: phrase.value });
        status.textContent = `Found in ${found.documents.length} of ${found.read} documents.`;
        for (const doc of found.documents) list.append(row(doc));
    } catch (error) {
        status.textContent = error.message;
    }
}

// One document: run the tool on it, and show what it found here.
async function every(doc, button, places) {
    button.disabled = true;
    try {
        const run = await syntext.tools.run('mentions', { document: doc.id, phrase: phrase.value },
            (now) => { button.textContent = now.progress?.message || 'Waiting'; });
        places.replaceChildren(...run.text.passages.map((passage) => element('p', passage.text)));
        button.remove();
    } catch (error) {
        button.textContent = error.message;
        button.disabled = false;
    }
}

function row(doc) {
    const link = element('a', doc.name);
    link.href = syntext.documentLink(doc.id, doc.page);
    const places = document.createElement('div');
    places.append(element('p', doc.text));
    const item = document.createElement('li');
    item.append(link, element('span', doc.count), places);
    if (doc.count > 1) {
        const button = element('button', `Show all ${doc.count}`);
        button.addEventListener('click', () => every(doc, button, places));
        item.append(button);
    }
    return item;
}

// textContent, never innerHTML: what a document says must not run as code.
function element(tag, text) {
    const made = document.createElement(tag);
    made.textContent = text;
    made.dir = 'auto';
    return made;
}

form.addEventListener('submit', (event) => { event.preventDefault(); search(); });
// The tool's result links here with the phrase.
phrase.value = new URLSearchParams(location.search).get('phrase') || '';
if (phrase.value) search();
