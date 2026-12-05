"""MIME types of stored course documents (documents.mime_type).

Dependency-free on purpose: chat/verify.py, quiz/provenance.py and exams/validation.py label locators by type,
and AI-1's cross-checks (services/ai-service/tests/ai1_ce.py) import those modules without core-api's upload
dependencies. app/uploads.py re-exports both names.
"""

PDF_MEDIA_TYPE = "application/pdf"
PPTX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
