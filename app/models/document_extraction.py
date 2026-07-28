"""Pydantic schema for app.services.document_extraction's LLM output.

Analogous in style to app.models.classifier.ClassifierResult (same
"validated LLM output" role) but for a different task's shape -- not
related to and not reused by that module.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel


class ExtractionResult(BaseModel):
    """Validated output schema for the document-metadata-extraction LLM
    call. Both fields are nullable: the LLM may not be able to confidently
    determine a customer name or doc type from a given file + surrounding
    text context, and guessing/fabricating either would actively corrupt
    the field for a future manual/automated search rather than just
    leaving it usefully empty.
    """

    extracted_customer: Optional[str] = None
    extracted_doc_type: Optional[str] = None
