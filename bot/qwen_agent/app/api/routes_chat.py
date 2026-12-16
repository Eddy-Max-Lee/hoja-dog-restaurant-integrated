from fastapi import APIRouter, Request

from qwen_agent.app.models.schemas import AgentChatRequest, ApiResponse, ChatResult, ModelChatRequest
from qwen_agent.app.services.chat_service import ChatService

router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("/model", response_model=ApiResponse[ChatResult])
async def model_chat(request_body: ModelChatRequest, request: Request) -> ApiResponse[ChatResult]:
    service: ChatService = request.app.state.chat_service
    result = await service.chat_model(request_body)
    return ApiResponse(success=True, data=result, error=None)


@router.post("/agent", response_model=ApiResponse[ChatResult])
async def agent_chat(request_body: AgentChatRequest, request: Request) -> ApiResponse[ChatResult]:
    service: ChatService = request.app.state.chat_service
    result = await service.chat_agent(request_body)
    return ApiResponse(success=True, data=result, error=None)
