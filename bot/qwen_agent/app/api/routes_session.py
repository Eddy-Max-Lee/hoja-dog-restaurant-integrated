from fastapi import APIRouter, Request

from qwen_agent.app.models.schemas import ApiResponse, SessionHistory
from qwen_agent.app.services.session_service import SessionService

router = APIRouter(prefix="/session", tags=["session"])


@router.get("/{session_id}", response_model=ApiResponse[SessionHistory])
async def get_session(session_id: str, request: Request) -> ApiResponse[SessionHistory]:
    service: SessionService = request.app.state.session_service
    result = service.get_session(session_id)
    return ApiResponse(success=True, data=result, error=None)


@router.delete("/{session_id}", response_model=ApiResponse[dict])
async def delete_session(session_id: str, request: Request) -> ApiResponse[dict]:
    service: SessionService = request.app.state.session_service
    result = service.delete_session(session_id)
    return ApiResponse(success=True, data=result, error=None)
