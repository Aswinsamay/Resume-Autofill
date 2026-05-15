"""
File parsing with a small registry of per-format parsers.

Supported formats: PDF, DOCX, TXT, MD, RTF, HTML/HTM.

Each parser:
  - Validates that the bytes look like the claimed format (where possible).
  - Returns plain extracted text.
  - Raises FileValidationError on any failure so the UI can surface a friendly message.

All paths share the same size cap (MAX_FILE_BYTES) and output cap (MAX_TEXT_CHARS).
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Callable, Optional

import docx
from bs4 import BeautifulSoup
from pypdf import PdfReader
from striprtf.striprtf import rtf_to_text

MAX_FILE_BYTES = 5 * 1024 * 1024  # 5 MB — also enforced via .streamlit/config.toml
MAX_TEXT_CHARS = 50_000

PDF_MAGIC = b"%PDF-"
DOCX_MAGIC = b"PK\x03\x04"  # DOCX files are ZIP archives.
RTF_MAGIC = b"{\\rtf"

# Allowed extensions exposed to the upload widget. Keep in sync with
# components/upload.py.
SUPPORTED_EXTENSIONS = ("pdf", "docx", "txt", "md", "rtf", "html", "htm")


class FileValidationError(ValueError):
    """Raised when an uploaded file fails size, type, or content validation."""


# ── magic-byte / content checks ────────────────────────────────────────────
def _is_pdf(b: bytes) -> bool:
    return b.startswith(PDF_MAGIC)


def _is_docx(b: bytes) -> bool:
    return b.startswith(DOCX_MAGIC)


def _is_rtf(b: bytes) -> bool:
    return b.lstrip().startswith(RTF_MAGIC)


def _is_html(b: bytes) -> bool:
    head = b[:1024].lstrip().lower()
    return head.startswith(b"<!doctype html") or head.startswith(b"<html") or b"<html" in head[:1024]


def _looks_like_binary(b: bytes) -> bool:
    """
    Heuristic check used for the text-ish formats (TXT, MD) where there's no
    reliable magic-byte signature. Rejects files that contain null bytes or a
    high proportion of non-text bytes — the typical fingerprint of a binary
    file renamed with a .txt extension.
    """
    sample = b[:8192]
    if b"\x00" in sample:
        return True
    text_bytes = set(range(32, 127)) | {9, 10, 13}  # printable + \t \n \r
    non_text = sum(1 for byte in sample if byte not in text_bytes and byte < 128)
    return len(sample) > 0 and (non_text / len(sample)) > 0.30


def _decode_text(b: bytes) -> str:
    """Decode UTF-8 with a Latin-1 fallback. Replacement chars are tolerated."""
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("latin-1", errors="replace")


# ── per-format parsers ─────────────────────────────────────────────────────
def _parse_pdf(b: bytes) -> str:
    try:
        reader = PdfReader(io.BytesIO(b))
        pages = [page.extract_text() or "" for page in reader.pages]
    except Exception as e:
        raise FileValidationError(f"Could not parse PDF: {e}") from e
    return "\n".join(pages).strip()


def _parse_docx(b: bytes) -> str:
    try:
        doc = docx.Document(io.BytesIO(b))
        return "\n".join(p.text for p in doc.paragraphs).strip()
    except Exception as e:
        raise FileValidationError(f"Could not parse DOCX: {e}") from e


def _parse_text(b: bytes) -> str:
    return _decode_text(b).strip()


def _parse_rtf(b: bytes) -> str:
    try:
        return rtf_to_text(_decode_text(b)).strip()
    except Exception as e:
        raise FileValidationError(f"Could not parse RTF: {e}") from e


def _parse_html(b: bytes) -> str:
    try:
        soup = BeautifulSoup(_decode_text(b), "html.parser")
        # Strip executable / styling blocks so we don't feed JS / CSS to the AI.
        for tag in soup(["script", "style", "noscript", "template"]):
            tag.decompose()
        text = soup.get_text(separator="\n")
    except Exception as e:
        raise FileValidationError(f"Could not parse HTML: {e}") from e
    # Collapse runs of blank lines that BeautifulSoup tends to leave behind.
    lines = [line.strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line).strip()


# ── registry ───────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class ParserSpec:
    parser: Callable[[bytes], str]
    magic_check: Optional[Callable[[bytes], bool]] = None
    label: str = ""


_PARSERS: dict[str, ParserSpec] = {
    ".pdf":  ParserSpec(parser=_parse_pdf,  magic_check=_is_pdf,  label="PDF"),
    ".docx": ParserSpec(parser=_parse_docx, magic_check=_is_docx, label="DOCX"),
    ".rtf":  ParserSpec(parser=_parse_rtf,  magic_check=_is_rtf,  label="RTF"),
    ".html": ParserSpec(parser=_parse_html, magic_check=_is_html, label="HTML"),
    ".htm":  ParserSpec(parser=_parse_html, magic_check=_is_html, label="HTML"),
    # TXT and MD have no reliable magic — we instead reject obvious binary files.
    ".txt":  ParserSpec(parser=_parse_text, magic_check=None,     label="Text"),
    ".md":   ParserSpec(parser=_parse_text, magic_check=None,     label="Markdown"),
}


def _spec_for(filename: str) -> tuple[str, ParserSpec]:
    lower = filename.lower()
    for ext, spec in _PARSERS.items():
        if lower.endswith(ext):
            return ext, spec
    raise FileValidationError(f"Unsupported file type: {filename}")


# ── public entrypoint ──────────────────────────────────────────────────────
def extract_text_from_file(uploaded_file) -> str:
    """
    Accepts a Streamlit UploadedFile object.
    Returns extracted plain text, bounded by MAX_TEXT_CHARS.
    Raises FileValidationError on bad size, wrong magic bytes, or parse failure.
    """
    file_bytes = uploaded_file.read()

    if len(file_bytes) == 0:
        raise FileValidationError("Uploaded file is empty.")
    if len(file_bytes) > MAX_FILE_BYTES:
        raise FileValidationError(
            f"File is too large ({len(file_bytes) / 1024 / 1024:.1f} MB). "
            f"Max allowed: {MAX_FILE_BYTES // (1024 * 1024)} MB."
        )

    ext, spec = _spec_for(uploaded_file.name)

    if spec.magic_check is not None and not spec.magic_check(file_bytes):
        raise FileValidationError(
            f"File has a {ext} extension but does not look like a valid {spec.label} file."
        )

    if spec.magic_check is None and _looks_like_binary(file_bytes):
        raise FileValidationError(
            f"File has a {ext} extension but appears to contain binary data, "
            f"not text. If this is a real document, please convert it to PDF or DOCX."
        )

    text = spec.parser(file_bytes)

    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS]
    return text
