"""
API Key authentication (tiêu chí 6).

  • Client gửi header  X-API-Key: <key>
  • Key phải trùng biến môi trường AGENT_API_KEY
  • Thiếu hoặc sai key → HTTP 401 (không phải 403 hay 422)
  • AGENT_API_KEY chưa đặt → chặn mọi request (fail closed), không bao giờ "mở cửa" vì quên cấu hình
"""
import secrets

from fastapi import HTTPException, Security
from fastapi.security import APIKeyHeader

from app.config import settings

# auto_error=False: thiếu header thì FastAPI không tự trả 403, để mình trả 401 đúng hợp đồng
_api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
_expected_key = settings.agent_api_key.encode()


async def verify_api_key(api_key: str | None = Security(_api_key_header)) -> str:
    """Dependency cho /ask. `async` vì chỉ so chuỗi trong RAM → chạy thẳng trên event loop,
    không tốn một lượt chuyển sang threadpool. compare_digest so trong thời gian không đổi
    để không lộ key qua timing."""
    if not (_expected_key and api_key and secrets.compare_digest(api_key.encode(), _expected_key)):
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing API key",
            headers={"WWW-Authenticate": "ApiKey"},
        )
    return api_key
