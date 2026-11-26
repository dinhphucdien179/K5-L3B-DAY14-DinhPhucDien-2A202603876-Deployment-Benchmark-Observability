"""
Production AI Agent — Part 6 Final Project.

POST /ask   : X-API-Key (401) → rate limit (429) → budget (402) → gọi LLM → ghi chi phí
GET /health : liveness — process còn sống là 200, KHÔNG phụ thuộc Redis
GET /ready  : readiness — PING Redis, lỗi → 503 (load balancer ngừng gửi traffic, không restart)
Log         : mỗi dòng là 1 JSON object ra stdout (tiêu chí 10)
Tắt êm      : uvicorn tự xử lý SIGTERM — ngừng nhận kết nối mới, chờ request đang chạy xong, rồi
              chạy phần shutdown của lifespan (ghi log, đóng kết nối Redis) và thoát với code 0.
              Không tự đăng ký handler SIGTERM để khỏi đè handler của uvicorn (tiêu chí 11).
"""
import json
import logging
import sys
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from urllib.parse import urlsplit

import redis
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.auth import verify_api_key
from app.config import settings
from app.cost_guard import check_budget, record_cost
from app.rate_limiter import check_rate_limit
from app.redis_client import r, redis_healthy
from utils.mock_llm import ask as llm_ask


# ─────────────────────────────────────────────────────────
# Structured logging — 1 bản ghi = 1 dòng JSON (tiêu chí 10)
# ─────────────────────────────────────────────────────────
class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "lvl": record.levelname,
            "event": record.getMessage(),
        }
        ctx = getattr(record, "ctx", None)
        if ctx:
            payload.update(ctx)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)   # traceback chỉ nằm trong log
        return json.dumps(payload, ensure_ascii=False, default=str)


def _build_logger() -> logging.Logger:
    log = logging.getLogger("agent")
    log.setLevel(settings.log_level)
    log.propagate = False          # không đi qua root logger / handler dạng text của uvicorn
    if not log.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        log.addHandler(handler)
    return log


logger = _build_logger()


def log_event(event: str, level: int = logging.INFO, exc_info: bool = False, **fields) -> None:
    logger.log(level, event, exc_info=exc_info, extra={"ctx": fields})


# ─────────────────────────────────────────────────────────
# Middleware: request id + thời gian + log JSON + chặn lỗi chưa xử lý
# ─────────────────────────────────────────────────────────
class RequestLogMiddleware:
    """ASGI middleware thuần (không dùng BaseHTTPMiddleware → không tốn thêm task / stream bọc
    mỗi request): gắn X-Request-ID, đo thời gian, log 1 dòng JSON mỗi request, và biến lỗi chưa
    xử lý thành 500 JSON gọn — client không bao giờ thấy stack trace."""

    _SKIP_LOG = frozenset({"/health"})   # healthcheck gọi định kỳ → không log cho đỡ nhiễu

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = uuid.uuid4().hex[:12]
        start = time.perf_counter()
        status = 500
        started = False

        async def send_with_request_id(message):
            nonlocal status, started
            if message["type"] == "http.response.start":
                started = True
                status = message["status"]
                message["headers"] = [*message.get("headers", ()),
                                      (b"x-request-id", request_id.encode())]
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            log_event("unhandled_error", logging.ERROR, exc_info=True,
                      request_id=request_id, method=scope["method"], path=scope["path"])
            if started:
                raise   # response đã gửi dở → để server đóng kết nối
            await JSONResponse({"detail": "Internal server error", "request_id": request_id},
                               status_code=500)(scope, receive, send_with_request_id)
        finally:
            if scope["path"] not in self._SKIP_LOG:
                log_event("request", method=scope["method"], path=scope["path"], status=status,
                          ms=round((time.perf_counter() - start) * 1000, 1), request_id=request_id)


# ─────────────────────────────────────────────────────────
# App + lifespan (startup / graceful shutdown)
# ─────────────────────────────────────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    log_event("startup", environment=settings.environment, port=settings.port,
              rate_limit_per_minute=settings.rate_limit_per_minute,
              daily_budget_usd=settings.daily_budget_usd,
              monthly_budget_usd=settings.monthly_budget_usd,
              redis_host=urlsplit(settings.redis_url).hostname,   # chỉ host: URL có thể chứa mật khẩu
              api_key_configured=bool(settings.agent_api_key))
    if not settings.agent_api_key:
        log_event("config_warning", logging.WARNING,
                  detail="AGENT_API_KEY is empty: POST /ask returns 401 for every request")
    yield
    # Tới đây uvicorn đã ngừng nhận kết nối mới và đã chờ các request đang chạy xong
    log_event("shutdown", detail="in-flight requests finished, closing Redis connections")
    try:
        r.close()
    except redis.RedisError:
        pass


_docs_enabled = settings.environment != "production"
app = FastAPI(
    title="Production AI Agent",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs" if _docs_enabled else None,          # production không lộ tài liệu API
    redoc_url=None,
    openapi_url="/openapi.json" if _docs_enabled else None,
)
app.add_middleware(RequestLogMiddleware)


@app.exception_handler(redis.RedisError)
async def redis_unavailable(request: Request, exc: redis.RedisError):
    # Không kiểm được rate limit / budget thì từ chối (fail closed), không gọi LLM "không giới hạn"
    log_event("redis_error", logging.ERROR, path=request.url.path, error=type(exc).__name__)
    return JSONResponse({"detail": "Service temporarily unavailable, please retry"},
                        status_code=503, headers={"Retry-After": "5"})


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    # 422 gọn: chỉ vị trí + lý do, không lặp lại input của client
    errors = [{"loc": list(e["loc"]), "msg": e["msg"]} for e in exc.errors()]
    return JSONResponse({"detail": errors}, status_code=422)


# ─────────────────────────────────────────────────────────
# Endpoints
# ─────────────────────────────────────────────────────────
class AskRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)     # "   " → rỗng → 422

    question: str = Field(..., min_length=1, max_length=2000)
    user_id: str | None = Field(default=None, max_length=64)  # hợp đồng cho phép gửi kèm


_STARTED = time.monotonic()


@app.get("/health")
async def health():
    """Liveness: process còn sống → 200. KHÔNG chạm Redis: Redis chết thì restart agent
    cũng không chữa được, chỉ làm mất luôn các request đang chạy."""
    return {"status": "ok", "uptime_seconds": round(time.monotonic() - _STARTED, 1),
            "environment": settings.environment}


@app.get("/ready")
def ready():
    """Readiness: chỉ nhận traffic khi Redis (rate limit + cost guard) dùng được, không thì 503."""
    if not redis_healthy():
        raise HTTPException(status_code=503, detail="Not ready: Redis unavailable")
    return {"status": "ready"}


def estimate_tokens(text: str) -> int:
    """~4 ký tự / token — cùng quy ước với mock LLM ở Part 7."""
    return max(1, len(text) // 4)


@app.post("/ask")
def ask(body: AskRequest, api_key: str = Depends(verify_api_key)):
    """`def` (không async): mock LLM dùng time.sleep và client Redis là sync → FastAPI chạy hàm
    này trong threadpool, event loop vẫn rảnh để nhận request khác."""
    check_rate_limit(api_key)          # 429
    check_budget()                     # 402
    answer = llm_ask(body.question)
    input_tokens, output_tokens = estimate_tokens(body.question), estimate_tokens(answer)
    cost = record_cost(input_tokens, output_tokens)
    return {
        "question": body.question,
        "answer": answer,
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens,
                  "cost_usd": round(cost, 8)},
    }
