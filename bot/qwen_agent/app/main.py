from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from qwen_agent.app.api.routes_chat import router as chat_router
from qwen_agent.app.api.routes_health import router as health_router
from qwen_agent.app.api.routes_session import router as session_router
from qwen_agent.app.core.config import get_settings
from qwen_agent.app.core.errors import AppError
from qwen_agent.app.db.repository import ConversationRepository
from qwen_agent.app.services.chat_service import ChatService, build_provider
from qwen_agent.app.services.session_service import SessionService


def create_app() -> FastAPI:
    settings = get_settings()
    repository = ConversationRepository(settings.db_path)
    provider = build_provider(settings)

    app = FastAPI(title=settings.app_name, version="0.1.0")
    app.state.chat_service = ChatService(repository, provider)
    app.state.session_service = SessionService(repository)

    @app.exception_handler(AppError)
    async def app_error_handler(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "success": False,
                "data": None,
                "error": {"code": exc.code, "message": exc.message},
            },
        )

    app.include_router(health_router, prefix="/api/v1")
    app.include_router(chat_router, prefix="/api/v1")
    app.include_router(session_router, prefix="/api/v1")

    return app


app = create_app()
