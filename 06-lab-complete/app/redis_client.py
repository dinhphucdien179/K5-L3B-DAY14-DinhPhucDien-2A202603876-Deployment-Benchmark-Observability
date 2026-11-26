"""
Kết nối Redis dùng chung cho rate limiter và cost guard.

  • Một client (bên trong là ConnectionPool, thread-safe) cho cả process; endpoint `def`
    chạy trong threadpool dùng chung pool này, không mở kết nối mới mỗi request.
  • Lazy: tạo client CHƯA mở kết nối nào → app khởi động được khi Redis chưa sẵn sàng.
  • Timeout ngắn (1 s): Redis chết thì /ready trả 503 ngay, request không treo lâu.
"""
import redis

from app.config import settings

r = redis.Redis.from_url(
    settings.redis_url,
    decode_responses=True,
    socket_connect_timeout=1.0,
    socket_timeout=1.0,
    health_check_interval=30,   # kết nối nằm im > 30 s thì PING lại trước khi dùng
)


def redis_healthy() -> bool:
    """Cho GET /ready: PING được Redis → True; mọi lỗi kết nối / timeout → False."""
    try:
        return bool(r.ping())
    except redis.RedisError:
        return False
