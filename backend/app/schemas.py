from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class FeedbackCreate(BaseModel):
    source: str = Field(..., max_length=64, examples=["formulaire", "email", "twitter"])
    raw_text: str = Field(..., min_length=1)
    customer_email: str | None = Field(default=None, max_length=255)
    customer_phone: str | None = Field(default=None, max_length=32)


class FeedbackRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source: str
    external_ref: str | None = None
    customer_email: str | None = None
    customer_phone: str | None = None
    raw_text: str
    category: str | None
    urgency: str | None
    sentiment: str | None
    created_at: datetime


class WorkflowLogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    feedback_id: int
    action_type: str
    detail: str | None
    created_at: datetime


class FeedbackWithActions(FeedbackRead):
    workflow_logs: list[WorkflowLogRead] = Field(default_factory=list)


class FacebookCollectSummary(BaseModel):
    post_id: str | None
    post_preview: str | None
    comments_total: int
    imported: int
    skipped: int
    feedbacks: list[FeedbackWithActions] = Field(default_factory=list)


class CsvImportSummary(BaseModel):
    rows_total: int
    imported: int
    skipped: int
    errors: list[str] = Field(default_factory=list)


class StatsSummary(BaseModel):
    total: int
    by_category: dict[str, int] = Field(default_factory=dict)
    by_urgency: dict[str, int] = Field(default_factory=dict)
    by_sentiment: dict[str, int] = Field(default_factory=dict)


class BotPreviewIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=12000)

    @field_validator("text", mode="before")
    @classmethod
    def strip_text(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip()
        return v


class BotPreviewOut(BaseModel):
    category: str
    urgency: str
    sentiment: str
    categorization_source: str = Field(
        ...,
        description="ollama | openai | keywords | ollama_failed | openai_failed",
    )


class WorkflowActionPreview(BaseModel):
    action_type: str
    title: str
    detail: str
    requires_email: bool = False
    requires_phone: bool = False


class BotAnalysisWithActionsOut(BotPreviewOut):
    actions: list[WorkflowActionPreview] = Field(default_factory=list)


class WorkflowDispatchPreviewIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=12000)
    category: str = Field(..., min_length=1, max_length=128)
    urgency: str = Field(..., min_length=1, max_length=32)
    sentiment: str = Field(..., min_length=1, max_length=32)
    selected_action_type: str | None = Field(default=None, max_length=64)
    customer_email: str | None = Field(default=None, max_length=255)
    customer_phone: str | None = Field(default=None, max_length=32)


class WorkflowDispatchActionResult(BaseModel):
    action_type: str
    status: str
    detail: str


class WorkflowDispatchOut(BaseModel):
    sent_actions: list[WorkflowDispatchActionResult] = Field(default_factory=list)
