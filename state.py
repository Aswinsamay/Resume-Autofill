"""
Server-side session state for the profile form.

A single ProfileState lives in memory per visitor, keyed by an opaque cookie.
This is fine for a demo or single-instance deployment; for production replace
the in-memory ``_STORE`` with Redis (or any external KV) keyed by ``session_id``.

All form mutations (upload-autofill, clear-field, add-entry, remove-entry,
clear-all) flow through helper functions defined here so the routes in
``main.py`` stay thin.
"""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import Request, Response
from pydantic import BaseModel, Field

SESSION_COOKIE = "planorama_session"
SESSION_MAX_AGE = 60 * 60 * 24  # 24 hours


# ── Schema ──────────────────────────────────────────────────────────────────
class ExperienceEntry(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    company: str = ""
    title: str = ""
    start_date: str = ""
    end_date: str = ""
    description: str = ""

    def is_empty(self) -> bool:
        return not any(
            v.strip()
            for v in (
                self.company,
                self.title,
                self.start_date,
                self.end_date,
                self.description,
            )
        )


class EducationEntry(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex[:8])
    institution: str = ""
    degree: str = ""
    field: str = ""
    graduation_year: str = ""

    def is_empty(self) -> bool:
        return not any(
            v.strip()
            for v in (
                self.institution,
                self.degree,
                self.field,
                self.graduation_year,
            )
        )


class Classification(BaseModel):
    is_resume: bool
    confidence: str
    reason: str


class ProfileState(BaseModel):
    full_name: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    current_title: str = ""
    summary: str = ""
    skills_text: str = ""
    experience: list[ExperienceEntry] = Field(default_factory=list)
    education: list[EducationEntry] = Field(default_factory=list)
    # AI provenance — list (not set) so it serialises cleanly.
    ai_filled_keys: list[str] = Field(default_factory=list)
    ai_confidence: dict[str, str] = Field(default_factory=dict)
    classification: Optional[Classification] = None
    injection_flags: list[str] = Field(default_factory=list)

    # ── Helpers ─────────────────────────────────────────────────────────────
    def mark_ai_filled(self, key: str, confidence: str = "") -> None:
        if key not in self.ai_filled_keys:
            self.ai_filled_keys.append(key)
        if confidence:
            self.ai_confidence[key] = confidence

    def is_ai_filled(self, key: str) -> bool:
        return key in self.ai_filled_keys

    def section_caption(self, field_keys: list[str]) -> dict | None:
        """
        For section-level "✨ Auto-filled by AI..." captions.
        Returns dict with `worst_confidence` (the lowest confidence in the
        section) or None if nothing in the section was AI-filled.
        """
        filled = [k for k in field_keys if self.is_ai_filled(k)]
        if not filled:
            return None
        confidences = {self.ai_confidence.get(k, "") for k in filled} - {""}
        worst = (
            "low" if "low" in confidences
            else "medium" if "medium" in confidences
            else "high" if "high" in confidences
            else ""
        )
        return {"worst": worst, "filled_count": len(filled)}


SCALAR_FIELDS: list[tuple[str, str, str]] = [
    # (state_attribute, label, widget_type)
    ("full_name",     "Full Name",            "input"),
    ("email",         "Email",                "input"),
    ("phone",         "Phone",                "input"),
    ("location",      "Location",             "input"),
    ("current_title", "Current Title",        "input"),
    ("summary",       "Professional Summary", "area"),
]


# ── Session store ──────────────────────────────────────────────────────────
_STORE: dict[str, ProfileState] = {}


def get_state(request: Request, response: Response) -> ProfileState:
    """
    FastAPI dependency that returns the caller's ProfileState, creating one
    (and a cookie) on first visit. Always sets/refreshes the cookie's max-age.
    """
    sid = request.cookies.get(SESSION_COOKIE)
    if not sid or sid not in _STORE:
        sid = uuid.uuid4().hex
        _STORE[sid] = ProfileState()
    response.set_cookie(
        SESSION_COOKIE,
        sid,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
    )
    return _STORE[sid]


def reset_state(request: Request, response: Response) -> ProfileState:
    """Wipe state and return a fresh ProfileState for the same cookie id."""
    sid = request.cookies.get(SESSION_COOKIE) or uuid.uuid4().hex
    _STORE[sid] = ProfileState()
    response.set_cookie(
        SESSION_COOKIE,
        sid,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
    )
    return _STORE[sid]


# ── Mutators ────────────────────────────────────────────────────────────────
def sync_form_into_state(state: ProfileState, form: dict) -> None:
    """
    Persist the values currently in the user's form into state. Called at the
    top of every state-mutating route so we never lose typed-but-not-saved
    edits when the user clicks Add / Remove / Clear / Confirm.
    """
    for key, _label, _widget in SCALAR_FIELDS:
        if key in form:
            value = (form.get(key) or "").strip()
            setattr(state, key, value)
            # Once the user types over an AI value, drop the AI-filled flag.
            field_key = f"field_{key}"
            if value != "" and field_key in state.ai_filled_keys:
                # Heuristic: if the value differs from what the AI provided,
                # treat the user as having edited it. We don't track the
                # original value, so we conservatively keep the badge for now.
                pass

    if "skills_text" in form:
        state.skills_text = (form.get("skills_text") or "").strip()

    # Sync experience entries by id
    for entry in state.experience:
        prefix = f"exp_{entry.id}_"
        for field in ("company", "title", "start_date", "end_date", "description"):
            form_key = prefix + field
            if form_key in form:
                setattr(entry, field, (form.get(form_key) or "").strip())

    # Sync education entries by id
    for entry in state.education:
        prefix = f"edu_{entry.id}_"
        for field in ("institution", "degree", "field", "graduation_year"):
            form_key = prefix + field
            if form_key in form:
                setattr(entry, field, (form.get(form_key) or "").strip())


def autofill_from_extraction(state: ProfileState, extracted: dict) -> None:
    """
    Apply the AI's extracted profile to state.

    Behaviour:
      - Scalars and skills are OVERWRITTEN when the AI provides a non-empty value.
      - Experience and education are APPENDED so combining multiple uploads (or
        AI-filling on top of manual entries) preserves the user's existing data.
      - Empty AI output (null values, blank strings, all-empty entries) is ignored.
    """
    # Scalars
    for key, _label, _widget in SCALAR_FIELDS:
        item = extracted.get(key) or {}
        value = item.get("value")
        if isinstance(value, str) and value.strip():
            setattr(state, key, value.strip())
            state.mark_ai_filled(f"field_{key}", item.get("confidence", ""))

    # Skills
    skills_item = extracted.get("skills") or {}
    skills_raw = skills_item.get("value") or []
    skills_clean = [s.strip() for s in skills_raw if isinstance(s, str) and s.strip()]
    if skills_clean:
        state.skills_text = ", ".join(skills_clean)
        state.mark_ai_filled("field_skills_text", skills_item.get("confidence", ""))

    # Experience
    exp_item = extracted.get("experience") or {}
    exp_added = 0
    for entry in exp_item.get("value") or []:
        if not isinstance(entry, dict):
            continue
        new_entry = ExperienceEntry(
            company=(entry.get("company") or "").strip(),
            title=(entry.get("title") or "").strip(),
            start_date=(entry.get("start_date") or "").strip(),
            end_date=(entry.get("end_date") or "").strip(),
            description=(entry.get("description") or "").strip(),
        )
        if new_entry.is_empty():
            continue
        state.experience.append(new_entry)
        exp_added += 1
    if exp_added:
        state.mark_ai_filled(
            "field_experience_ids",
            exp_item.get("confidence", ""),
        )

    # Education
    edu_item = extracted.get("education") or {}
    edu_added = 0
    for entry in edu_item.get("value") or []:
        if not isinstance(entry, dict):
            continue
        new_entry = EducationEntry(
            institution=(entry.get("institution") or "").strip(),
            degree=(entry.get("degree") or "").strip(),
            field=(entry.get("field") or "").strip(),
            graduation_year=(entry.get("graduation_year") or "").strip(),
        )
        if new_entry.is_empty():
            continue
        state.education.append(new_entry)
        edu_added += 1
    if edu_added:
        state.mark_ai_filled(
            "field_education_ids",
            edu_item.get("confidence", ""),
        )


def clear_scalar(state: ProfileState, key: str) -> None:
    if key in {f for f, _, _ in SCALAR_FIELDS}:
        setattr(state, key, "")
    elif key == "skills_text":
        state.skills_text = ""
    field_key = f"field_{key}"
    if field_key in state.ai_filled_keys:
        state.ai_filled_keys.remove(field_key)
    state.ai_confidence.pop(field_key, None)


def add_experience(state: ProfileState) -> ExperienceEntry:
    entry = ExperienceEntry()
    state.experience.append(entry)
    return entry


def remove_experience(state: ProfileState, eid: str) -> bool:
    before = len(state.experience)
    state.experience = [e for e in state.experience if e.id != eid]
    return len(state.experience) < before


def clear_all_experience(state: ProfileState) -> None:
    state.experience = []
    if "field_experience_ids" in state.ai_filled_keys:
        state.ai_filled_keys.remove("field_experience_ids")
    state.ai_confidence.pop("field_experience_ids", None)


def add_education(state: ProfileState) -> EducationEntry:
    entry = EducationEntry()
    state.education.append(entry)
    return entry


def remove_education(state: ProfileState, eid: str) -> bool:
    before = len(state.education)
    state.education = [e for e in state.education if e.id != eid]
    return len(state.education) < before


def clear_all_education(state: ProfileState) -> None:
    state.education = []
    if "field_education_ids" in state.ai_filled_keys:
        state.ai_filled_keys.remove("field_education_ids")
    state.ai_confidence.pop("field_education_ids", None)


def collect_skills_list(state: ProfileState) -> list[str]:
    return [s.strip() for s in state.skills_text.split(",") if s.strip()]
