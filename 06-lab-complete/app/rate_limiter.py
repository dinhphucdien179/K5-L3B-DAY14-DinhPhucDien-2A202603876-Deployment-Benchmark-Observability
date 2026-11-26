"""
Rate limiting (tiêu chí 7): tối đa RATE_LIMIT_PER_MINUTE request / 60 giây (sliding window)
cho MỖI API key, state nằm trong Redis.

Mỗi request = 1 Lua script chạy NGUYÊN TỬ trên Redis (sorted set, score = thời điểm ms):
  ZREMRANGEBYSCORE (bỏ request cũ hơn 60 s) → ZCARD (đếm) → còn chỗ: ZADD + PEXPIRE
                                                          → hết chỗ: trả số ms phải chờ
Vì sao Lua thay vì 4 lệnh rời:
  • Nguyên tử: 2 worker / nhiều instance gọi cùng lúc cũng không lọt quá giới hạn (không race
    giữa bước đếm và bước ghi).
  • 1 round-trip mạng mỗi request (EVALSHA) thay vì 4.
  • Lấy giờ bằng TIME của Redis → mọi instance dùng chung một đồng hồ, không lệch giờ giữa máy.
  • Request bị từ chối KHÔNG được ghi vào window → chờ đúng Retry-After là gọi lại được.
State nằm trong Redis nên restart agent vẫn còn (script chấm restart agent để kiểm tra).
"""
import hashlib
import math
import uuid

from fastapi import HTTPException

from app.config import settings
from app.redis_client import r

WINDOW_MS = 60_000

_SLIDING_WINDOW = r.register_script("""
local key    = KEYS[1]
local window = tonumber(ARGV[1])
local limit  = tonumber(ARGV[2])
local t      = redis.call('TIME')
local now    = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window)
local count = redis.call('ZCARD', key)
if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local wait = window
  if oldest[2] then wait = tonumber(oldest[2]) + window - now end
  return {0, wait}
end
redis.call('ZADD', key, now, ARGV[3])
redis.call('PEXPIRE', key, window)
return {1, limit - count - 1}
""")


def _bucket(key: str) -> str:
    """Tên key Redis theo hash của API key — ai đọc được Redis cũng không thấy key thật."""
    return "rl:" + hashlib.sha256(key.encode()).hexdigest()[:16]


def check_rate_limit(key: str) -> None:
    """Gọi đầu /ask. Vượt giới hạn → HTTP 429 kèm Retry-After (giây)."""
    allowed, value = _SLIDING_WINDOW(
        keys=[_bucket(key)],
        args=[WINDOW_MS, settings.rate_limit_per_minute, uuid.uuid4().hex],
    )
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded",
            headers={
                "Retry-After": str(max(1, math.ceil(int(value) / 1000))),
                "X-RateLimit-Limit": str(settings.rate_limit_per_minute),
                "X-RateLimit-Remaining": "0",
            },
        )
