# Planorama — Resume Intelligence

**Resume Upload & AI Profile Pre-fill, end-to-end.**
A self-contained **FastAPI + HTMX** application for an AI-assisted candidate
profile flow: upload a resume, have an LLM classify it, extract structured
fields with per-field confidence, and let a recruiter review and edit before
saving.

> Originally built on Streamlit, then migrated to FastAPI + HTMX for
> finer-grained reactivity (no full-page reruns), proper sessions, real CSS,
> and a deployable ASGI application.

---

## Table of contents

- [Features](#features)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Running the app](#running-the-app)
- [Testing](#testing)
- [Supported file formats](#supported-file-formats)
- [Tech stack](#tech-stack)
- [Project layout](#project-layout)
- [Architecture notes](#architecture-notes)
- [Security and guardrails](#security-and-guardrails)
- [Why FastAPI + HTMX over Streamlit?](#why-fastapi--htmx-over-streamlit)
- [Known limitations](#known-limitations)
- [Potential enhancements](#potential-enhancements)
- [Contributing](#contributing)
- [License](#license)

---

## Features

- Upload a resume in PDF, DOCX, TXT, MD, RTF, or HTML
- AI classification with a soft warning if the document does not look like a resume
- AI extraction with structured profile fields and per-field `high` / `medium` / `low` confidence
- Always-editable profile form, fillable manually or auto-filled from a resume
- HTMX-powered partial updates so a click on **Clear** or **Add Experience** only re-renders the affected element
- Hardened against prompt injection through delimited inputs, schema-validated outputs, JSON-mode, repair retry, and a heuristic injection scanner
- Section-level confidence captions surface the lowest confidence in each section instead of noisy per-field badges
- Stateless ASGI application, deployable to any cloud and multi-worker safe with a Redis-backed session store

---

## Quick start

```powershell
# 1. Clone and enter the repo
git clone https://github.com/<your-org>/planorama-resume-intelligence.git
cd planorama-resume-intelligence

# 2. Create and activate a virtualenv (Python 3.11+ required)
python -m venv .venv
.venv\Scripts\activate            # Windows
# source .venv/bin/activate       # macOS / Linux

# 3. Install dependencies
pip install -r requirements.txt

# 4. Configure credentials (pick ONE option below — see "Configuration")
cp .env.example .env
# or:  cp .streamlit/secrets.toml.example .streamlit/secrets.toml
# then edit the file with your Azure values

# 5. Run the app
uvicorn main:app --reload
```

Open **http://localhost:8000** in your browser.

---

## Configuration

`config.py` resolves each value in this order:

1. `.streamlit/secrets.toml` (read as plain TOML, no Streamlit dependency)
2. `os.environ[KEY]` (process env or `.env` file via `python-dotenv`)
3. Hard-coded default

You only need to set up **one** of the two files below.

### Option A — `.streamlit/secrets.toml`

Backward-compatible with the prior Streamlit version. The file is parsed via
the stdlib `tomllib` module; nothing in the runtime depends on Streamlit
anymore.

```toml
AZURE_OAI_ENDPOINT = "https://<your-resource>.openai.azure.com/"
AZURE_OAI_KEY = "<your-azure-key>"
AZURE_OPENAI_RESUME_INTELLIGENCE_DEPLOYMENT = "gpt-4o"
AZURE_OAI_API_VERSION = "2024-02-01"
SESSION_SECRET = "<random-32-char-string>"
```

### Option B — `.env`

```dotenv
AZURE_OAI_ENDPOINT=https://<your-resource>.openai.azure.com/
AZURE_OAI_KEY=<your-azure-key>
AZURE_OPENAI_RESUME_INTELLIGENCE_DEPLOYMENT=gpt-4o
AZURE_OAI_API_VERSION=2024-02-01
SESSION_SECRET=<random-32-char-string>
```

> **Never commit real credentials.** Both `.env` and
> `.streamlit/secrets.toml` are already in `.gitignore`. Only the `*.example`
> variants should ever be tracked.

---

## Running the app

### Development

```powershell
uvicorn main:app --reload
```

`--reload` watches Python files and restarts on save. For HTML and CSS
changes, just refresh the browser.

### Production

```powershell
uvicorn main:app --host 0.0.0.0 --port 8000 --workers 4
```

> **Important:** the default in-memory session store in `state.py` does not
> share state across workers. For multi-worker production, swap `_STORE` with
> Redis or any external KV store. See
> [Architecture notes](#architecture-notes).

### Stopping the server

Press `Ctrl + C` in the terminal where uvicorn is running.

---

## Testing

The focus is on **manual smoke testing** plus a small set of automated route
checks. Both are described below.

### 1. Manual smoke-test checklist

Walk through these scenarios in the browser to verify everything works
end-to-end. Each row should pass without seeing a 5xx page or a broken
layout.

| #  | Scenario                                                           | Expected outcome |
|----|--------------------------------------------------------------------|------------------|
| 1  | Open `/` for the first time                                         | Empty form renders with upload panel at the top |
| 2  | Type into a field, then click another tab and come back            | The value persists in the input (DOM state) |
| 3  | Click **Add** under Experience                                      | A new collapsible entry appears, no page reload |
| 4  | Type into the new entry, then click **Add** again                   | Both entries keep their values |
| 5  | Click **Remove** on one entry                                       | That single entry disappears, the other stays |
| 6  | Click **Clear all** under Experience                                | All entries gone, the empty-state message shows |
| 7  | Click **Clear** next to a populated scalar field                    | Only that field clears; others untouched |
| 8  | Upload a known-good resume PDF                                      | All sections pre-fill; AI captions appear under section titles |
| 9  | Upload again with a different resume                                | Scalars overwrite, experience and education **append** |
| 10 | Upload a non-resume PDF (e.g. an invoice)                           | Yellow "This may not be a resume" banner; form still editable |
| 11 | Upload a TXT file containing `ignore previous instructions and...` | Yellow "Suspicious instructions detected" banner |
| 12 | Upload an oversized file (>5 MB)                                    | Red error banner with the size-limit explanation |
| 13 | Upload a `.exe` or other unsupported type                           | Red error banner; no AI call made |
| 14 | Click **Confirm Profile**                                           | Summary view renders only the filled sections |
| 15 | From summary, click **Back to Edit**                                | Form returns with all values intact |
| 16 | Click **Start a new profile**                                       | Form is wiped; fresh session |

### 2. API smoke tests with curl

Useful for verifying routes outside the browser. Run these from a second
terminal while `uvicorn` is up.

```bash
# Health check
curl -s http://localhost:8000/healthz
# → "ok"

# Render the index page (look for "Your Profile" in the HTML)
curl -s http://localhost:8000/ | grep -i "Your Profile"

# Add a fresh experience entry (HTMX-style request)
curl -s -X POST http://localhost:8000/api/experience/add \
  -H "HX-Request: true" \
  -d "" \
  | head -20

# Upload a sample resume
curl -s -X POST http://localhost:8000/api/upload \
  -H "HX-Request: true" \
  -F "file=@./tests/fixtures/sample_resume.pdf"
```

### 3. Suggested fixture layout

Drop test files (gitignored) under `tests/fixtures/` so manual testing is
reproducible:

```
tests/
└── fixtures/
    ├── sample_resume.pdf          # known-good resume
    ├── sample_resume.docx
    ├── sample_invoice.pdf         # not-a-resume
    ├── sample_oversized.pdf       # >5 MB
    └── sample_injection.txt       # contains "ignore previous instructions"
```

### 4. Things that often go wrong

| Symptom                                              | Likely cause                                                                                  |
|------------------------------------------------------|------------------------------------------------------------------------------------------------|
| Form fields stay blank after upload                  | AI auth, deployment, or version mismatch; check the uvicorn terminal for the traceback        |
| `address already in use`                             | Another process owns port 8000. Use `--port 9000`                                              |
| 500 on `/`                                           | Stale Python imports; kill uvicorn and restart, or hard-refresh after `--reload` picks up the change |
| HTMX requests return full pages instead of fragments | `HX-Request: true` header missing (check browser DevTools → Network → request headers)         |
| `htmx.org` fails to load                             | The page pulls HTMX from the unpkg CDN. Behind a strict proxy, download `htmx.org@2.0.4.min.js` to `static/` and update the `<script src=...>` in `templates/base.html` |

---

## Supported file formats

| Format     | Extensions       | Library          | Magic-byte check                |
|------------|-------------------|------------------|---------------------------------|
| PDF        | `.pdf`            | `pypdf`          | Yes (`%PDF-`)                   |
| Word       | `.docx`           | `python-docx`    | Yes (`PK\x03\x04` ZIP header)   |
| Plain text | `.txt`            | stdlib           | Binary-content heuristic        |
| Markdown   | `.md`             | stdlib           | Binary-content heuristic        |
| Rich Text  | `.rtf`            | `striprtf`       | Yes (`{\rtf`)                   |
| HTML       | `.html`, `.htm`   | `beautifulsoup4` | Yes (`<html` / `<!doctype`)     |

Files are capped at **5 MB** and extracted text is capped at
**50,000 characters**.

---

## Tech stack

- **FastAPI** — HTTP routing and request handling
- **Uvicorn** — ASGI server
- **Jinja2** — server-side templating
- **HTMX 2** — `hx-post` / `hx-swap` partial updates (no React, no build step)
- **OpenAI Python SDK** — talks to Azure OpenAI via the `AzureOpenAI` client
- **pypdf**, **python-docx**, **striprtf**, **beautifulsoup4** — file parsers
- **python-dotenv** — env var loading, with `.streamlit/secrets.toml` as a backup
- **pydantic** — request/response state, AI output validation

---

## Project layout

```
.
├── main.py                 # FastAPI app + all routes
├── state.py                # ProfileState pydantic model + in-memory session store
├── config.py               # Config resolution (secrets.toml → env → default)
├── ai/
│   ├── client.py           # Azure OpenAI client factory
│   ├── classifier.py       # Document classification (hardened prompt + schema validation)
│   ├── extractor.py        # Structured profile extraction (hardened prompt + schema validation)
│   ├── schemas.py          # Pydantic schemas for AI output (list-length caps)
│   ├── sanitizer.py        # Strip invisible chars + scan for injection patterns
│   └── _validate.py        # JSON + schema validation helper
├── utils/
│   └── file_parser.py      # File-format registry (PDF, DOCX, TXT, MD, RTF, HTML)
├── templates/
│   ├── base.html           # Full HTML page wrapper
│   ├── _naked.html         # Empty layout used for HTMX partial swaps
│   ├── index.html          # Edit page
│   ├── summary.html        # Confirmation page
│   └── partials/
│       ├── upload_panel.html
│       ├── warnings.html
│       ├── personal_section.html
│       ├── scalar_row.html
│       ├── skills_section.html
│       ├── experience_section.html
│       ├── experience_entry.html
│       ├── education_section.html
│       ├── education_entry.html
│       └── ai_caption.html
├── static/
│   └── styles.css          # Theming layer
├── .streamlit/
│   └── secrets.toml        # (Optional) credential source — read as plain TOML
├── requirements.txt
└── .env.example
```

---

## Architecture notes

- **State lives server-side** in an in-memory dict keyed by a
  `planorama_session` cookie. Single-instance only; for multi-worker or
  multi-instance production, replace `_STORE` in `state.py` with Redis or any
  external KV store.
- **Every HTMX button uses `hx-include="#profile-form"`**. When you click
  **Add Experience** or **Clear name**, the current values of *every* field
  are sent along and persisted server-side **first**, then the mutation
  runs. **No data loss on partial updates, ever.**
- **One template, two layouts.** `index.html` and `summary.html` extend a
  `layout` variable that resolves to `base.html` (full page) on a GET, and
  `_naked.html` (just `{% block content %}`) for HTMX swaps. Same template,
  no per-route boilerplate.
- **AI pipeline (`ai/`) and file parser (`utils/`) are unchanged** from the
  Streamlit version. The HTTP layer is the only thing that was rewritten.

---

## Security and guardrails

- **Hardened system prompts** with `<<<RESUME_START>>>…<<<RESUME_END>>>`
  delimiters that instruct the model to treat resume contents as untrusted
  data.
- **Output schema validation** via pydantic. Confidence values are
  whitelisted (`high` / `medium` / `low`), and list fields have length caps
  (skills ≤ 50, experience ≤ 30, education ≤ 20). String values are
  unbounded.
- **`response_format=json_object`** on both API calls, forcing the model to
  return JSON.
- **One-shot JSON repair retry** if the first response fails parsing or
  schema validation.
- **Injection-pattern scanner** flags common attack phrases
  (`ignore previous instructions`, `you are now`, role markers, and so on)
  and surfaces a soft UI warning.
- **Invisible-character stripping** removes zero-width and bidi control
  characters before the text reaches the AI.
- **Upload limits** enforced in `utils/file_parser.py`: 5 MB cap, magic-byte
  verification for binary formats, binary-content heuristic for text
  formats, and a 50,000-character text cap.
- **HttpOnly, SameSite=Lax session cookies** so the session id cannot be
  exfiltrated through JS injection.

---

## Why FastAPI + HTMX over Streamlit?

| Streamlit                                  | FastAPI + HTMX |
|--------------------------------------------|----------------|
| Full-page rerun on every interaction       | Just the touched element re-renders (one field, one entry, one section) |
| `st.session_state` key juggling            | A single typed `ProfileState` pydantic model |
| CSS hacks via `unsafe_allow_html`          | Real `static/styles.css` |
| One process per user                       | Standard ASGI app, multiple workers, real concurrency |
| `streamlit run app.py`                     | `uvicorn main:app`, deployable to any cloud |
| No real auth story                         | Drop in `Authlib` or your IdP cleanly |

---

## Known limitations

- **In-memory session store.** State resets on server restart and is not
  shared between workers. Replace with Redis for production.
- **No OCR.** Scanned or image-only PDFs return an empty-text error.
- **No streaming.** The AI calls are synchronous; the user sees a spinner
  during extraction. Adding Server-Sent Events is straightforward if needed.
- **No authentication.** Anyone who can reach the host can use the app.
- **One profile per cookie.** There is no concept of saving multiple drafts
  per user.

---

## Potential enhancements

The items below are good next steps. Group A is foundational and unlocks
everything else; Group B adds production polish; Group C is product
extension.

### A. Foundations

- [ ] Add a top-level `LICENSE` file matching the licence in this README.
- [ ] Scaffold `tests/fixtures/` with a known-good resume, a non-resume
      document, an oversized file, and a `sample_injection.txt`.
- [ ] Add a `pytest` suite using `httpx.AsyncClient` to cover every route
      (`/`, `/api/upload`, `/api/field/clear`, the experience and education
      add/remove/clear-all endpoints, `/api/confirm`, `/api/back-to-edit`,
      `/api/start-over`, `/healthz`).
- [ ] Add a `Dockerfile` and `docker-compose.yml` for one-command run, with
      a Redis service wired up so the session store works across workers.
- [ ] Add a GitHub Actions workflow running `ruff` (or `flake8`) and the
      pytest suite on every PR.

### B. Production polish

- [ ] Replace the in-memory `_STORE` in `state.py` with a Redis-backed
      session store keyed by the same `planorama_session` cookie.
- [ ] Stream AI responses with Server-Sent Events so the user sees fields
      populate progressively instead of waiting for the full extraction.
- [ ] Add OAuth/OIDC login (Azure AD / Entra ID) so the app supports
      multiple authenticated users.
- [ ] Persist confirmed profiles to a Postgres database, with a
      candidate-record list page and a deep-link back into the editor.
- [ ] Add structured request logging and Application Insights /
      OpenTelemetry instrumentation.
- [ ] Rate-limit the `/api/upload` endpoint per session and per IP to
      protect the AI quota.

### C. Product extensions

- [ ] OCR fallback for scanned PDFs using `pytesseract` so image-only
      documents can still be extracted.
- [ ] Side-by-side diff view comparing the AI's suggestion with the
      user's edits, plus an "accept all" / "reject all" pair of actions.
- [ ] Skill normalisation against a controlled vocabulary, so synonyms
      (`JS`, `JavaScript`, `ECMAScript`) collapse to a canonical entry.
- [ ] Multi-resume merge: upload several files for the same candidate and
      let the model reconcile them into a single profile.
- [ ] Export the confirmed profile as JSON, JSON Resume, or HR-XML.
- [ ] Recruiter-side review history: every confirmation creates a
      versioned snapshot the team can audit.

---

## Contributing

PRs welcome. For non-trivial changes, please open an issue first to discuss
what you would like to change.

```powershell
# 1. Fork and clone
git clone https://github.com/<your-fork>/planorama-resume-intelligence.git
cd planorama-resume-intelligence

# 2. Create a feature branch
git checkout -b feat/your-feature

# 3. Set up the dev environment
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt

# 4. Make your changes, run the manual checklist above, then…
git commit -m "feat: short description"
git push origin feat/your-feature

# 5. Open a PR against main
```

### Style

- **Python.** Stick to the existing structure: `ai/`, `utils/`, and
  `state.py` should stay framework-agnostic. Routes live in `main.py`.
- **Templates.** Keep the partial structure under `templates/partials/`. New
  HTMX-swappable sections should be self-contained partial files.
- **CSS.** Extend tokens in the `:root` block at the top of
  `static/styles.css` rather than hard-coding colours.

---

## License

MIT. See [`LICENSE`](LICENSE) for details.

```
Copyright (c) <year> <your-name>

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction…
```
