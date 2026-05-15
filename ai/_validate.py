"""
Tiny helper that parses JSON and validates it against a pydantic schema,
turning both failure modes into a single `AIResponseError`.
"""

from __future__ import annotations

import json
from typing import Type, TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)


class AIResponseError(Exception):
    """Raised when the AI response is not valid JSON or doesn't match the schema."""


def parse_and_validate(raw: str, schema: Type[T]) -> T:
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise AIResponseError(f"AI response was not valid JSON: {e}") from e

    try:
        return schema.model_validate(data)
    except ValidationError as e:
        raise AIResponseError(
            f"AI response did not match the expected schema: {e.errors()[:3]}"
        ) from e
