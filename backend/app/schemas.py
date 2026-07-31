from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


class UserRegister(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6, max_length=128)
    full_name: str = Field(..., min_length=2, max_length=255)
    matricule: str = Field(..., min_length=2, max_length=64, description="Matricule Orange")

    @field_validator("full_name", "matricule", mode="before")
    @classmethod
    def strip_text(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip()
        return v


class UserLogin(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    matricule: str
    role: str
    created_at: datetime


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserRead


class PasswordReset(BaseModel):
    """Réinitialisation : email + matricule pour vérifier l’identité."""

    email: EmailStr
    matricule: str = Field(..., min_length=2, max_length=64)
    new_password: str = Field(..., min_length=6, max_length=128)

    @field_validator("matricule", mode="before")
    @classmethod
    def strip_matricule(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip()
        return v


class PasswordResetOut(BaseModel):
    message: str


class FeedbackCreate(BaseModel):
    source: str = Field(..., max_length=64, examples=["formulaire", "email", "twitter"])
    raw_text: str = Field(..., min_length=1)
    customer_email: str | None = Field(default=None, max_length=255)
    customer_phone: str | None = Field(default=None, max_length=32)
    external_ref: str | None = Field(default=None, max_length=255, description="Dédoublonnage (ex. fb_sel:… depuis le scraping).")

    @field_validator("external_ref", mode="before")
    @classmethod
    def strip_external_ref(cls, v: object) -> object:
        if v is None:
            return None
        if isinstance(v, str):
            s = v.strip()
            return s or None
        return v


class FeedbackRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    owner_user_id: int | None = None
    source: str
    external_ref: str | None = None
    customer_email: str | None = None
    customer_phone: str | None = None
    raw_text: str
    category: str | None
    urgency: str | None
    sentiment: str | None
    categorization_source: str | None = None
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


class FeedbackBulkDeleteIn(BaseModel):
    ids: list[int] = Field(..., min_length=1)


class FeedbackBulkDeleteOut(BaseModel):
    deleted: int
    not_found: list[int] = Field(default_factory=list)


class FacebookCollectSummary(BaseModel):
    post_id: str | None
    post_preview: str | None = Field(
        default=None,
        description="Résumé court : extrait ou corps du post.",
    )
    post_preview_author: str | None = Field(default=None, description="Auteur / page (Selenium), si détecté.")
    post_preview_body: str | None = Field(default=None, description="Texte principal (Selenium), si détecté.")
    comments_total: int
    imported: int
    skipped: int
    feedbacks: list[FeedbackWithActions] = Field(default_factory=list)


class FacebookSeleniumCollectIn(BaseModel):
    """Corps optionnel pour `POST /collect/facebook/selenium-post-comments`."""

    post_url: str | None = Field(
        default=None,
        max_length=2048,
        description="URL du post Facebook ; si absent, utilise FACEBOOK_SELENIUM_POST_URL dans .env",
    )
    post_only: bool = False

    @field_validator("post_url", mode="before")
    @classmethod
    def strip_post_url(cls, v: object) -> object:
        if v is None:
            return None
        if isinstance(v, str):
            s = v.strip()
            return s or None
        return v


class ScrapedCommentItem(BaseModel):
    text: str = Field(..., min_length=1, max_length=12000)
    external_ref: str = Field(..., max_length=255)
    display_author: str | None = Field(default=None, description="Nom affiché (heuristique).")
    display_body: str | None = Field(default=None, description="Texte du commentaire (heuristique).")
    profile_url: str | None = Field(
        default=None,
        description="Lien public du profil Facebook, seulement si Selenium l'a trouvé dans le commentaire.",
    )


class FacebookSeleniumScrapeOut(BaseModel):
    """Résultat du scraping seul (aucun enregistrement en base)."""

    post_preview: str | None = None
    post_preview_author: str | None = None
    post_preview_body: str | None = None
    post_preview_profile_url: str | None = None
    comments_total: int
    comments_excluded_no_profile: int = 0
    comments: list[ScrapedCommentItem] = Field(default_factory=list)


class FacebookWatchScanIn(BaseModel):
    """Source Facebook à vérifier manuellement pour la veille."""

    source_url: str | None = Field(default=None, max_length=2048)
    keywords: list[str] = Field(default_factory=lambda: ["Orange", "Orange Tunisie"])


class FacebookWatchPost(BaseModel):
    post_url: str
    text: str
    author: str | None = None
    matched_keywords: list[str] = Field(default_factory=list)
    direct_post_url: bool = True


class FacebookWatchAlertRead(FacebookWatchPost):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source_url: str
    first_seen_at: datetime
    last_seen_at: datetime

    @field_validator("matched_keywords", mode="before")
    @classmethod
    def split_keywords(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value


class FacebookWatchScanOut(BaseModel):
    source_url: str
    checked_posts: int
    matches: list[FacebookWatchPost] = Field(default_factory=list)
    new_alerts: int = 0
    active_alerts: list[FacebookWatchAlertRead] = Field(default_factory=list)


class FacebookWatchJobOut(BaseModel):
    job_id: str
    status: str
    message: str | None = None
    result: FacebookWatchScanOut | None = None


class CsvImportSummary(BaseModel):
    rows_total: int
    imported: int
    skipped: int
    errors: list[str] = Field(default_factory=list)


class DayCount(BaseModel):
    date: str
    count: int = 0


class StatsSummary(BaseModel):
    total: int
    high_urgency: int = 0
    negative_sentiment: int = 0
    last_7_days: int = 0
    by_category: dict[str, int] = Field(default_factory=dict)
    by_urgency: dict[str, int] = Field(default_factory=dict)
    by_sentiment: dict[str, int] = Field(default_factory=dict)
    by_source: dict[str, int] = Field(default_factory=dict)
    by_day: list[DayCount] = Field(default_factory=list)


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


class FeedbackDispatchIn(BaseModel):
    """Relance une action (e-mail / SMS) sur un retour déjà enregistré."""

    action_type: str = Field(..., min_length=1, max_length=64)
    customer_email: str | None = Field(default=None, max_length=255)
    customer_phone: str | None = Field(default=None, max_length=32)

    @field_validator("action_type", mode="before")
    @classmethod
    def strip_action_type(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip()
        return v


class WorkflowDispatchActionResult(BaseModel):
    action_type: str
    status: str
    detail: str


class WorkflowDispatchOut(BaseModel):
    sent_actions: list[WorkflowDispatchActionResult] = Field(default_factory=list)


class ChatMessageIn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=4000)


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)
    history: list[ChatMessageIn] = Field(default_factory=list, max_length=12)


class ChatResponse(BaseModel):
    reply: str
    sources_used: int = 0
    model: str = "mistral"
    rag_previews: list[str] = Field(default_factory=list)
