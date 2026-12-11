import json
from uuid import UUID
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ChatRequest(BaseModel):
    """Chat JSON accepts a question, request UUID and optional conversation/model IDs.

    ``project_id`` only chooses the project of a new conversation; it is not
    authorization. The server checks it, and it is rejected with an existing
    ``conversation_id`` because a conversation's project never changes.
    """
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    request_id: UUID
    conversation_id: UUID | None = None
    project_id: str | None = Field(default=None, min_length=1, max_length=36)
    message: str = Field(min_length=1)
    model_id: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _project_only_for_new_conversation(self) -> "ChatRequest":
        """Reject a project choice for an existing conversation."""
        if self.project_id is not None and self.conversation_id is not None:
            raise ValueError("project_id is only allowed for a new conversation")
        return self


ChatEventType = Literal["accepted", "context", "delta", "citations", "completed", "error"]


@dataclass(frozen=True)
class ChatStreamEvent:
    """Named SSE event with public JSON data, including committed admission IDs."""
    event: ChatEventType
    data: dict[str, object]

    def to_sse(self) -> str:
        """Encode event/data lines; the blank line terminates each SSE message."""
        return f"event: {self.event}\ndata: {json.dumps(self.data, ensure_ascii=False, separators=(',', ':'))}\n\n"
