"""
Config resolution: prefer .streamlit/secrets.toml (loaded as plain TOML) and
fall back to environment variables (which may come from a .env file).

Precedence per key:
  1. .streamlit/secrets.toml   (read directly via tomllib — no Streamlit dependency)
  2. os.environ[KEY]           (process env or .env file)
  3. hard-coded default

The Streamlit secrets file is supported purely for backward compatibility with
the previous version of this app. New deployments should use environment
variables / .env exclusively.
"""

import os
import tomllib
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

_SECRETS_FILE = Path(__file__).parent / ".streamlit" / "secrets.toml"
_SECRETS: dict = {}
if _SECRETS_FILE.exists():
    try:
        with _SECRETS_FILE.open("rb") as f:
            _SECRETS = tomllib.load(f)
    except Exception:
        _SECRETS = {}


def _get(key: str, default: str = "") -> str:
    if key in _SECRETS:
        value = _SECRETS[key]
        if value not in (None, ""):
            return str(value)
    return os.getenv(key, default)


# ── Azure AI Foundry / Azure OpenAI ────────────────────────────────────────
AZURE_ENDPOINT = _get("AZURE_OAI_ENDPOINT", "")
AZURE_API_KEY = _get("AZURE_OAI_KEY", "")
AZURE_DEPLOYMENT = _get("AZURE_OPENAI_RESUME_INTELLIGENCE_DEPLOYMENT", "gpt-4o")
AZURE_API_VERSION = _get("AZURE_OAI_API_VERSION", "2024-02-01")

# ── Web app config ─────────────────────────────────────────────────────────
SESSION_SECRET = _get(
    "SESSION_SECRET",
    "dev-only-secret-please-override-in-production",
)
