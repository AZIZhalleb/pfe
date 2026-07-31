"""Assistant opérateur — chat Ollama + RAG léger."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps_auth import get_current_user
from app.models import User
from app.schemas import ChatMessageIn, ChatRequest, ChatResponse
from app.services.chat_rag import answer_operator_chat

router = APIRouter()

CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[Session, Depends(get_db)]


@router.post("", response_model=ChatResponse)
def operator_chat(
    body: ChatRequest,
    current_user: CurrentUser,
    db: DbSession,
):
    history = [{"role": m.role, "content": m.content} for m in body.history]
    reply, sources_used, model, previews = answer_operator_chat(
        db,
        owner_user_id=current_user.id,
        message=body.message,
        history=history,
    )
    return ChatResponse(
        reply=reply,
        sources_used=sources_used,
        model=model,
        rag_previews=previews,
    )
