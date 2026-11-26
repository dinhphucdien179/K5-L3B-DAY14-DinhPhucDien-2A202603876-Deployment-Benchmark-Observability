"""
Cost guard (tiêu chí 8): chặn khi tổng chi phí LLM vượt ngân sách ngày HOẶC tháng.

  • Ngân sách tính cho cả service (bảo vệ tiền), cộng dồn trong Redis → mọi worker / instance
    dùng chung, restart không mất.
  • Key theo ngày / tháng UTC (cost:day:2026-11-26, cost:month:2026-11) → sang ngày / tháng mới
    là sang key mới (tự "reset"), key cũ tự hết hạn nhờ EXPIRE.
  • check_budget(): 1 lệnh MGET.  record_cost(): 1 pipeline, INCRBYFLOAT là lệnh nguyên tử
    nên 2 worker cộng cùng lúc không mất số (không đọc–cộng–ghi ở Python).
"""
from datetime import datetime, timezone

from fastapi import HTTPException

from app.config import settings
from app.redis_client import r

# Giá USD / 1K tokens (tham khảo gpt-4o-mini)
PRICE_INPUT_PER_1K = 0.00015
PRICE_OUTPUT_PER_1K = 0.0006

_DAY_TTL_S = 2 * 24 * 3600
_MONTH_TTL_S = 32 * 24 * 3600


def _keys() -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    return f"cost:day:{now:%Y-%m-%d}", f"cost:month:{now:%Y-%m}"


def check_budget() -> None:
    """Gọi TRƯỚC khi gọi LLM. Hết budget ngày hoặc tháng → raise HTTPException(status_code=402)."""
    day_used, month_used = (float(v or 0.0) for v in r.mget(*_keys()))
    if day_used >= settings.daily_budget_usd or month_used >= settings.monthly_budget_usd:
        raise HTTPException(
            status_code=402,
            detail={
                "error": "Budget exceeded",
                "daily_used_usd": round(day_used, 6),
                "daily_budget_usd": settings.daily_budget_usd,
                "monthly_used_usd": round(month_used, 6),
                "monthly_budget_usd": settings.monthly_budget_usd,
            },
        )


def record_cost(input_tokens: int, output_tokens: int) -> float:
    """Gọi SAU khi gọi LLM. Cộng chi phí của request vào tổng ngày + tháng, trả về chi phí request."""
    cost = input_tokens / 1000 * PRICE_INPUT_PER_1K + output_tokens / 1000 * PRICE_OUTPUT_PER_1K
    day_key, month_key = _keys()
    pipe = r.pipeline(transaction=True)
    pipe.incrbyfloat(day_key, cost)
    pipe.expire(day_key, _DAY_TTL_S)
    pipe.incrbyfloat(month_key, cost)
    pipe.expire(month_key, _MONTH_TTL_S)
    pipe.execute()
    return cost
