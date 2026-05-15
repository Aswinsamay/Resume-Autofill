"""
Pydantic schemas that bound and validate the AI's JSON output.

These act as a safety net: if the model returns malformed JSON, the wrong shape,
or unexpected values for `confidence`, validation will fail and the caller can
either retry or surface a clean error to the user instead of letting bad data
flow into the UI.

Note: per-string length caps have been removed. List-length caps remain to
prevent the UI from being flooded with thousands of fabricated entries.
"""

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

Confidence = Literal["high", "medium", "low"]


# ── Classifier ─────────────────────────────────────────────────────────────
class Classification(BaseModel):
    is_resume: bool
    confidence: Confidence
    reason: str


# ── Extractor field wrappers ───────────────────────────────────────────────
class ShortStringField(BaseModel):
    value: Optional[str] = None
    confidence: Confidence


class LongStringField(BaseModel):
    value: Optional[str] = None
    confidence: Confidence


class SkillsField(BaseModel):
    value: Optional[List[str]] = Field(None, max_length=50)
    confidence: Confidence


class ExperienceEntry(BaseModel):
    company: Optional[str] = None
    title: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    description: Optional[str] = None


class ExperienceField(BaseModel):
    value: Optional[List[ExperienceEntry]] = Field(None, max_length=30)
    confidence: Confidence


class EducationEntry(BaseModel):
    institution: Optional[str] = None
    degree: Optional[str] = None
    field: Optional[str] = None
    graduation_year: Optional[str] = None


class EducationField(BaseModel):
    value: Optional[List[EducationEntry]] = Field(None, max_length=20)
    confidence: Confidence


class ExtractedProfile(BaseModel):
    full_name: ShortStringField
    email: ShortStringField
    phone: ShortStringField
    location: ShortStringField
    current_title: ShortStringField
    summary: LongStringField
    skills: SkillsField
    experience: ExperienceField
    education: EducationField
