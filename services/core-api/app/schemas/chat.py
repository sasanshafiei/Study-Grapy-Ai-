"""Public response schemas of the chat history and feedback endpoints (revision 0014; docs/chat-history.md).

Validated with extra="forbid" before sending, like the other read models. A stored answer has the shape of
the chat stream's terminal `done` event, plus `feedback`.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChatSessionItem(_Strict):
    id: str
    title: str = Field(description="The first question of the conversation, cut to 80 characters.")
    message_count: int = Field(ge=0)
    created_at: str
    updated_at: str = Field(description="Time of the latest stored answer.")


class ChatSessionList(_Strict):
    items: list[ChatSessionItem]


class ChatHistoryMessage(_Strict):
    id: str
    role: Literal["user", "assistant"]
    text: str
    citations: list[dict[str, Any]] = Field(description="As delivered in the done event; [] for questions.")
    grounded: bool | None = Field(description="null for questions.")
    used_web: bool
    scope: Literal["class_only", "class_plus_external", "class_plus_web"]
    topic_ids: list[str]
    created_at: str
    feedback: Literal["up", "down"] | None


class ChatMessageList(_Strict):
    session_id: str
    items: list[ChatHistoryMessage] = Field(description="Oldest first; the newest `limit` messages.")


class ChatFeedbackResult(_Strict):
    message_id: str
    feedback: Literal["up", "down"] | None
