from qwen_agent.app.core.errors import AppError
from qwen_agent.app.db.repository import ConversationRepository
from qwen_agent.app.models.schemas import SessionHistory


class SessionService:
    def __init__(self, repository: ConversationRepository):
        self.repository = repository

    def get_session(self, session_id: str) -> SessionHistory:
        items = self.repository.list_by_session(session_id)
        if not items:
            raise AppError(404, "session_not_found", f"Session '{session_id}' was not found.")
        return SessionHistory(session_id=session_id, items=items)

    def delete_session(self, session_id: str) -> dict:
        deleted = self.repository.delete_session(session_id)
        if not deleted:
            raise AppError(404, "session_not_found", f"Session '{session_id}' was not found.")
        return {"deleted": True, "session_id": session_id}
