# SyntextAI

Turn your company's documents into an instant, cited knowledge base your whole
team can ask questions of. Upload your PDFs, manuals, contracts and notes, and
get back answers that point to the exact page they came from.

SyntextAI is free and open source, and it runs on your own server. Your
documents, your database and your accounts stay with you. There is no sign-up,
no per-seat pricing, and nothing phones home.

## What it does

- **Ask questions across all your documents** and get an answer with its sources
  linked, so you can click straight to the page it is quoting.
- **Reads real documents**, including scanned PDFs and the tables inside them,
  using [Docling](https://github.com/DS4SD/docling).
- **Hybrid search** (meaning, keywords and exact matches together), so a question
  phrased differently from the document still finds it.
- **Teams and workspaces**, so a company can keep different sets of documents
  separate and invite colleagues.
- **Local email and password accounts.** No external identity provider.

## Requirements

- A server (or a laptop, to try it) with [Docker](https://docs.docker.com/get-docker/)
  and the Docker Compose plugin.
- 8 GB of memory (16 GB is comfortable), 4 CPU cores (2 will work) and 30 GB of
  disk. Reading PDFs is the heavy part: text, tables and scanned pages are
  extracted on your own server, and a large document takes about 3 GB of memory
  while it is read. No GPU is needed unless you run the AI model on the same
  machine.
- An API key for a language model provider that speaks the OpenAI API. This can
  be a hosted one such as [DeepInfra](https://deepinfra.com/) or OpenAI, or your
  own on-premise model server (vLLM, Ollama, LM Studio, and so on). This is the
  one outside service the app needs, and it is one you choose and point it at.

## Quick start

```bash
git clone <this-repository> syntextai
cd syntextai
cp env.example .env
```

Open `.env` and set the handful of required values (see **Configuration** below).
At minimum you need a database password, a secret key, the public URL, and your
model provider's key. Add the owner of this install there too:

```
OWNER_EMAIL=you@yourcompany.com
OWNER_PASSWORD=choose-at-least-10-characters
COMPANY_NAME=Your Company
```

Then:

```bash
docker compose -f docker-compose.selfhost.yml up -d --build
```

The first build takes a while: it compiles the web interface and downloads the
document-reading models into the image. On its first start Syntext creates your
company and your owner account from those three lines. Open
**http://localhost:3000** (or whatever `APP_URL` you set) and sign in with that
email and password. Everyone else joins by invitation from **Settings > Team**;
nobody can sign themselves up.

`OWNER_PASSWORD` is only a starting password. The first time you sign in,
Syntext asks you to choose your own, and from then on your password lives only in
Syntext's database. `.env` is never read for it again, so you can delete
`OWNER_PASSWORD` from it. Change your password any time in **Settings > Password**.

Invite your team from **Settings > Team**. If email is not set up, Team shows each
invite link for you to copy and send yourself, so nothing depends on email.

To follow along while it starts:

```bash
docker compose -f docker-compose.selfhost.yml logs -f app
```

## Configuration

Everything is set in `.env`. The bundled `docker-compose.selfhost.yml` points the
app at its own PostgreSQL and Redis, so you do not configure those.

**Required**

| Variable | What it is |
| --- | --- |
| `DATABASE_PASSWORD` | The password for the bundled database. Choose a strong one. |
| `INTERNAL_API_SECRET` | A random secret the app signs internal links and document URLs with. Generate one with `openssl rand -hex 32`. |
| `APP_URL` | The URL people reach the app at, e.g. `http://localhost:3000` while testing or `https://syntext.yourcompany.com` in production. |
| `CORS_ORIGINS` | The same origin(s) as `APP_URL`, comma separated. |
| `MODEL_ACCESS_KEY` | Your language-model provider's API key. |
| `INFERENCE_BASE_URL` | Your provider's OpenAI-compatible base URL (e.g. `https://api.deepinfra.com/v1/openai`). |
| `MODEL_CHAT_ID`, `MODEL_VISION_ID`, `MODEL_EMBEDDING_ID` | The model names to use for answering, reading figures, and search. `env.example` ships with sensible defaults. |

**Optional**

- **Email** (`SMTP_*`): set these to send invite and password-reset emails. Left
  unset, invitations still work: Team shows the invite link for you to copy and
  send yourself, and the app does not depend on email at all.
- **Object storage** (`STORAGE_BACKEND=s3` plus `S3_*`): by default documents are
  stored on disk in a Docker volume. Set these to use an S3-compatible store
  instead (MinIO, Garage, Amazon S3). See the Storage section of `env.example`.

Behind a public domain, put a reverse proxy (Caddy, nginx, Traefik) in front for
HTTPS and point it at the app on port 3000. Set `APP_URL` to the `https://` address
so sign-in cookies are marked secure.

## Your data and backups

Two Docker volumes hold everything that matters:

- `postgres_data` — your accounts, workspaces, documents' text and search index.
- `document_storage` — the original uploaded files (when using disk storage).

Back up those two and you have backed up the whole install. Nothing else is state.

## Updating

```bash
git pull
docker compose -f docker-compose.selfhost.yml up -d --build
```

The migration step runs automatically on start and brings the database schema up
to date before the app serves. Back up `postgres_data` first, as with any upgrade.

## Support and sponsorship

SyntextAI is free, and keeping it that way is the point. Two ways to help:

- **Need it set up, secured, or integrated for your team?** That is what I do.
  Setup, self-hosting, and support consulting is available through
  [Osas Inc](https://osas-inc.com).
- **Want to support the project directly?** Get in touch through
  [Osas Inc](https://osas-inc.com) to sponsor the work and help keep it free.

## Contributing

Issues and pull requests are welcome. For development, `docker-compose.local.yml`
runs the stack with hot reload; `docs/ENGINEERING_OVERVIEW.md` is the one-page map
of how the system fits together.

## License

[Apache License 2.0](LICENSE). You are free to use, modify, and run SyntextAI,
including commercially. See the LICENSE file for the full terms.
