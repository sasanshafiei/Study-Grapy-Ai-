"""CE's own chat and quiz protocol code, loaded read-only for AI-1 tests.

core-api and ai-service both name their package `app`, so CE modules are loaded under the alias package
`ce_app` straight from services/core-api/app (as conftest.py does for mastery). chat/verify.py and
chat/db.py import SQLAlchemy and CE's auth/course-access modules at module level for their database
functions; those names are replaced by inert stubs here. Only CE's pure functions are exercised
(validate_answer, validate_response, snippet_for, public_locator, the quiz provenance row check,
the usage/1 header parser);
nothing in core-api is modified, and no database or network is used.
"""

from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

CE_APP = Path(__file__).resolve().parents[3] / "services" / "core-api" / "app"


def _stub(name: str, **attrs) -> None:
    if name not in sys.modules:
        module = types.ModuleType(name)
        module.__dict__.update(attrs)
        sys.modules[name] = module


def _load():
    if "ce_app" not in sys.modules:
        package = types.ModuleType("ce_app")
        package.__path__ = [str(CE_APP)]
        sys.modules["ce_app"] = package
    try:
        import sqlalchemy  # noqa: F401
    except ImportError:
        _stub("sqlalchemy", text=lambda sql: sql)
        _stub("sqlalchemy.orm", Session=object, sessionmaker=object)
    _stub("ce_app.auth", CurrentUser=object)
    _stub("ce_app.services")
    sys.modules["ce_app.services"].__path__ = []
    _stub("ce_app.services.course_access", require_read=None)
    names = ("chat.protocol", "chat.verify", "quiz.protocol", "quiz.provenance")
    return [importlib.import_module(f"ce_app.{n}") for n in names]


chat_protocol, chat_verify, quiz_protocol, quiz_provenance = _load()

# CE's usage/1 header parser (app/usage.py): what CE would store from a provider's response headers.
ce_usage = importlib.import_module("ce_app.usage")

# CE's exam bank validation (M9-A1): AI exam drafts must be bodies it accepts as they are.
exam_validation = importlib.import_module("ce_app.exams.validation")
