from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pymupdf

PDF_MAGIC_BYTES = b"%PDF-"
MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_PAGES = 100
# A page is marked empty when stripped text length is 0.
# A document is rejected as no_extractable_text when total stripped characters across all pages < 1.
MIN_TOTAL_EXTRACTABLE_CHARS = 1


class PdfValidationError(Exception):
    """Safe, structured error for PDF validation and extraction failures."""

    def __init__(self, code: str, message: str, status_code: int):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


@dataclass(frozen=True)
class ExtractedDocument:
    page_count: int
    pages: list[dict[str, Any]]
    empty_page_numbers: list[int]
    total_characters: int


def extract_pdf_pages(pdf_path: Path) -> ExtractedDocument:
    """Validate and extract text page-by-page using PyMuPDF.

    Rejects encrypted PDFs (even with empty password), corrupted PDFs,
    PDFs with zero or > MAX_PAGES physical pages, and fully scanned/no-text PDFs.
    Mixed PDFs containing both text and empty pages are accepted with empty-page metadata.
    """
    try:
        # Read into memory before opening so PyMuPDF never holds a Windows file lock
        # that could block compensating cleanup if parsing/validation fails.
        pdf_bytes = pdf_path.read_bytes()
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        raise PdfValidationError(
            code="invalid_pdf",
            message="The uploaded file is not a valid or readable PDF.",
            status_code=422,
        ) from None

    try:
        if doc.is_encrypted:
            raise PdfValidationError(
                code="encrypted_pdf",
                message="Encrypted or password-protected PDFs are not supported.",
                status_code=422,
            )

        page_count = doc.page_count
        if page_count <= 0:
            raise PdfValidationError(
                code="invalid_pdf",
                message="The uploaded PDF contains no pages.",
                status_code=422,
            )

        if page_count > MAX_PAGES:
            raise PdfValidationError(
                code="too_many_pages",
                message=f"PDF exceeds the maximum supported limit of {MAX_PAGES} pages.",
                status_code=422,
            )

        pages: list[dict[str, Any]] = []
        empty_page_numbers: list[int] = []
        total_characters = 0

        for idx in range(page_count):
            page_number = idx + 1
            try:
                page = doc.load_page(idx)
                raw_text = page.get_text("text") or ""
            except Exception:
                raise PdfValidationError(
                    code="extraction_error",
                    message="Failed to extract text from the uploaded PDF.",
                    status_code=422,
                ) from None

            stripped = raw_text.strip()
            char_count = len(stripped)
            is_empty = char_count == 0
            if is_empty:
                empty_page_numbers.append(page_number)
            total_characters += char_count

            pages.append(
                {
                    "page_number": page_number,
                    "extracted_text": raw_text,
                    "character_count": char_count,
                    "is_empty": is_empty,
                }
            )

        if total_characters < MIN_TOTAL_EXTRACTABLE_CHARS:
            raise PdfValidationError(
                code="no_extractable_text",
                message=(
                    "No selectable text was found in this PDF. It appears to be scanned "
                    "or image-only, and OCR is not supported in this version."
                ),
                status_code=422,
            )

        return ExtractedDocument(
            page_count=page_count,
            pages=pages,
            empty_page_numbers=empty_page_numbers,
            total_characters=total_characters,
        )
    finally:
        doc.close()
