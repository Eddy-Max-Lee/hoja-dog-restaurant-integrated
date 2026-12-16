from fastapi import APIRouter

from qwen_agent.app.models.schemas import ApiResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=ApiResponse[dict])
async def health_check() -> ApiResponse[dict]:
    return ApiResponse(success=True, data={"status": "ok"}, error=None)
