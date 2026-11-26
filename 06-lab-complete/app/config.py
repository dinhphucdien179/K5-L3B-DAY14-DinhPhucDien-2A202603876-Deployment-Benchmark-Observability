"""
Config — 12-Factor: mọi cấu hình đọc từ biến môi trường (tiêu chí 9).

  • Đọc env MỘT lần khi tạo `settings`; module khác chỉ import `settings`, không gọi os.getenv rải rác.
  • Giá trị sai kiểu / ngoài miền (vd RATE_LIMIT_PER_MINUTE=abc hoặc 0) → lỗi ngay lúc khởi động
    (fail fast), không để lộ ra giữa chừng khi đang phục vụ request.
  • Không có secret mặc định: AGENT_API_KEY để trống thì /ask chặn mọi request (xem auth.py).
"""
import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    port: int = field(default_factory=lambda: int(os.getenv("PORT", "8000")))
    environment: str = field(default_factory=lambda: os.getenv("ENVIRONMENT", "development"))
    agent_api_key: str = field(default_factory=lambda: os.getenv("AGENT_API_KEY", ""))
    redis_url: str = field(default_factory=lambda: os.getenv("REDIS_URL", "redis://localhost:6379/0"))
    rate_limit_per_minute: int = field(
        default_factory=lambda: int(os.getenv("RATE_LIMIT_PER_MINUTE", "10")))
    daily_budget_usd: float = field(
        default_factory=lambda: float(os.getenv("DAILY_BUDGET_USD", "1.0")))
    monthly_budget_usd: float = field(
        default_factory=lambda: float(os.getenv("MONTHLY_BUDGET_USD", "10.0")))
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO").upper())

    def __post_init__(self):
        if self.rate_limit_per_minute < 1:
            raise ValueError("RATE_LIMIT_PER_MINUTE phải >= 1")
        if self.daily_budget_usd < 0 or self.monthly_budget_usd < 0:
            raise ValueError("DAILY_BUDGET_USD / MONTHLY_BUDGET_USD không được âm")


settings = Settings()
