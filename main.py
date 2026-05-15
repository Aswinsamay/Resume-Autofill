"""
FastAPI + HTMX entry point for the Planorama Resume AI Demo.

Architecture:
  - Routes return either a full page (`templates/index.html` or `summary.html`)
    or a small partial (`templates/partials/*.html`) that HTMX swaps into the DOM.
  - Every state-mutating route first calls ``sync_form_into_state`` so a click on
    "Add Experience" / "Clear" / etc. never throws away values the user just typed.
  - Per-visitor state lives in ``state._STORE`` (in-memory) keyed by the
    ``planorama_session`` cookie. Swap for Redis in production.

The AI pipeline (``ai/``) and file-parsing pipeline (``utils/``) are unchanged
from the Streamlit version — only the UI layer is new.
"""

from __future__ import annotations

import io
from pathlib import Path

from fastapi import Depends, FastAPI, File, Request, Response, UploadFile, status
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from ai._validate import AIResponseError
from ai.classifier import classify_document
from ai.extractor import extract_profile
from ai.sanitizer import sanitize_text
from state import (
    Classification,
    ProfileState,
    SCALAR_FIELDS,
    add_education,
    add_experience,
    autofill_from_extraction,
    clear_all_education,
    clear_all_experience,
    clear_scalar,
    collect_skills_list,
    get_state,
    remove_education,
    remove_experience,
    reset_state,
    sync_form_into_state,
)
from utils.file_parser import FileValidationError, extract_text_from_file

BASE_DIR = Path(__file__).parent

app = FastAPI(title="Planorama Resume AI Demo")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
templates = Jinja2Templates(directory=BASE_DIR / "templates")


# ── Helpers ────────────────────────────────────────────────────────────────
def _render(template: str, request: Request, state: ProfileState, **extra) -> HTMLResponse:
    """
    Single source of truth for the template context.

    Page templates (index.html / summary.html) extend a `layout` variable that
    we set here based on whether the request is an HTMX swap or a fresh page
    load — that way the same template renders either as a full HTML document
    or as a bare content fragment, with no per-route boilerplate.
    """
    is_htmx = request.headers.get("hx-request", "").lower() == "true"
    layout = "_naked.html" if is_htmx else "base.html"
    ctx = {
        "state": state,
        "scalar_fields": SCALAR_FIELDS,
        "layout": layout,
        **extra,
    }
    # Starlette 1.0 dropped the old `TemplateResponse(name, context)` form;
    # the request must now be passed as the first positional argument.
    return templates.TemplateResponse(request, template, ctx)


async def _form_dict(request: Request) -> dict:
    """Read the request's multipart/url-encoded form and return a plain dict."""
    form = await request.form()
    return {k: v for k, v in form.items() if not hasattr(v, "filename")}


# ── Page routes ────────────────────────────────────────────────────────────
@app.get("/", response_class=HTMLResponse)
async def index(
    request: Request,
    state: ProfileState = Depends(get_state),
):
    return _render("index.html", request, state)


# ── Upload + AI pipeline ───────────────────────────────────────────────────
@app.post("/api/upload", response_class=HTMLResponse)
async def upload(
    request: Request,
    response: Response,
    file: UploadFile = File(...),
    state: ProfileState = Depends(get_state),
):
    """
    Process the uploaded file end-to-end (parse → sanitise → classify → extract),
    autofill state on success, then re-render the entire #main region so all
    sections + warnings update at once.
    """
    error: str | None = None

    # Sync the user's current edits into state before mutating anything.
    form = await _form_dict(request)
    sync_form_into_state(state, form)

    # Wrap the UploadFile so file_parser sees the same .name / .read() shape
    # as a Streamlit UploadedFile.
    raw_bytes = await file.read()
    upload_proxy = _UploadFileLike(name=file.filename or "upload", data=raw_bytes)

    try:
        raw_text = extract_text_from_file(upload_proxy)
    except FileValidationError as e:
        error = str(e)
        raw_text = ""
    except Exception as e:  # noqa: BLE001
        error = f"Could not read this file: {e}"
        raw_text = ""

    if not error and not raw_text.strip():
        error = "Could not extract any text from this file. It may be scanned or image-based."

    if error is None:
        cleaned_text, injection_flags = sanitize_text(raw_text)
        state.injection_flags = injection_flags

        try:
            classification = classify_document(cleaned_text)
        except AIResponseError as e:
            error = (
                "The AI returned an unexpected response while classifying the document. "
                f"Please try again.\n\nDetails: {e}"
            )
            classification = None
        except Exception as e:  # noqa: BLE001
            error = (
                "AI classification failed. Please check your API credentials and try again. "
                f"Details: {e}"
            )
            classification = None

        if classification is not None:
            state.classification = Classification(**classification)
            if classification.get("is_resume"):
                try:
                    extracted = extract_profile(cleaned_text)
                except AIResponseError as e:
                    error = (
                        "The AI returned an unexpected response while extracting profile data. "
                        f"Please try again.\n\nDetails: {e}"
                    )
                    extracted = None
                except Exception as e:  # noqa: BLE001
                    error = f"AI extraction failed. Please try again. Details: {e}"
                    extracted = None

                if extracted is not None:
                    autofill_from_extraction(state, extracted)

    return _render("index.html", request, state, upload_error=error)


# ── Per-field actions (HTMX partials) ──────────────────────────────────────
@app.post("/api/field/clear", response_class=HTMLResponse)
async def clear_field(
    request: Request,
    field: str,
    state: ProfileState = Depends(get_state),
):
    form = await _form_dict(request)
    sync_form_into_state(state, form)
    clear_scalar(state, field)
    # Find the field's label/widget definition for re-rendering.
    label, widget = None, None
    for key, lbl, w in SCALAR_FIELDS:
        if key == field:
            label, widget = lbl, w
            break
    if label is None and field == "skills_text":
        return _render("partials/skills_section.html", request, state)
    return _render(
        "partials/scalar_row.html",
        request,
        state,
        field_key=field,
        label=label,
        widget=widget,
    )


# ── Experience ─────────────────────────────────────────────────────────────
@app.post("/api/experience/add", response_class=HTMLResponse)
async def experience_add(
    request: Request,
    state: ProfileState = Depends(get_state),
):
    form = await _form_dict(request)
    sync_form_into_state(state, form)
    entry = add_experience(state)
    return _render(
        "partials/experience_entry.html",
        request,
        state,
        entry=entry,
        index=len(state.experience),
    )


@app.delete("/api/experience/{eid}")
async def experience_remove(
    request: Request,
    eid: str,
    state: ProfileState = Depends(get_state),
):
    form = await _form_dict(request)
    sync_form_into_state(state, form)
    remove_experience(state, eid)
    # HTMX swaps the empty body in via hx-swap="delete" → the entry disappears.
    return PlainTextResponse("", status_code=status.HTTP_200_OK)


@app.post("/api/experience/clear-all", response_class=HTMLResponse)
async def experience_clear_all(
    request: Request,
    state: ProfileState = Depends(get_state),
):
    form = await _form_dict(request)
    sync_form_into_state(state, form)
    clear_all_experience(state)
    return _render("partials/experience_section.html", request, state)


# ── Education ──────────────────────────────────────────────────────────────
@app.post("/api/education/add", response_class=HTMLResponse)
async def education_add(
    request: Request,
    state: ProfileState = Depends(get_state),
):
    form = await _form_dict(request)
    sync_form_into_state(state, form)
    entry = add_education(state)
    return _render(
        "partials/education_entry.html",
        request,
        state,
        entry=entry,
        index=len(state.education),
    )


@app.delete("/api/education/{eid}")
async def education_remove(
    request: Request,
    eid: str,
    state: ProfileState = Depends(get_state),
):
    form = await _form_dict(request)
    sync_form_into_state(state, form)
    remove_education(state, eid)
    return PlainTextResponse("", status_code=status.HTTP_200_OK)


@app.post("/api/education/clear-all", response_class=HTMLResponse)
async def education_clear_all(
    request: Request,
    state: ProfileState = Depends(get_state),
):
    form = await _form_dict(request)
    sync_form_into_state(state, form)
    clear_all_education(state)
    return _render("partials/education_section.html", request, state)


# ── Confirm / Back to Edit / Start Over ────────────────────────────────────
@app.post("/api/confirm", response_class=HTMLResponse)
async def confirm(
    request: Request,
    state: ProfileState = Depends(get_state),
):
    form = await _form_dict(request)
    sync_form_into_state(state, form)
    return _render(
        "summary.html",
        request,
        state,
        skills_list=collect_skills_list(state),
    )


@app.post("/api/back-to-edit", response_class=HTMLResponse)
async def back_to_edit(
    request: Request,
    state: ProfileState = Depends(get_state),
):
    return _render("index.html", request, state)


@app.post("/api/start-over", response_class=HTMLResponse)
async def start_over(
    request: Request,
    response: Response,
):
    state = reset_state(request, response)
    return _render("index.html", request, state)


# ── Health ─────────────────────────────────────────────────────────────────
@app.get("/healthz", response_class=PlainTextResponse)
async def healthz() -> str:
    return "ok"


# ── Tiny adapter so utils/file_parser.py can stay unchanged ────────────────
class _UploadFileLike:
    """
    Mirror the subset of Streamlit's UploadedFile API that file_parser uses:
      - `.name`           (str)
      - `.read() -> bytes`
    Doing this here lets us reuse utils/file_parser.py verbatim.
    """

    def __init__(self, name: str, data: bytes):
        self.name = name
        self._buf = io.BytesIO(data)

    def read(self) -> bytes:
        return self._buf.getvalue()
