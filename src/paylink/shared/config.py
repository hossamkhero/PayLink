"""Settings, read from PAYLINK_* environment variables.

The business numbers from brief §2.6 live here or in the admin-editable tables (limit_policy,
fee_rule, promotion), never as literals in code (docs/RULES.md).
"""

from decimal import Decimal
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PAYLINK_")

    environment: str = "local"
    database_url: str = "postgresql://paylink:paylink@localhost:5432/paylink"
    redis_url: str | None = None
    event_stream: str = "paylink:events"
    worker_poll_seconds: float = 1.0
    retry_poll_seconds: float = 10.0

    # Login (requirements §5 A-8).
    session_cookie: str = "paylink_session"
    session_ttl_minutes: int = 12 * 60
    cookie_secure: bool = False

    # Business rules (docs/RULES.md).
    timezone: str = "Africa/Cairo"  # BR-1: when a day starts
    min_payment: Decimal = Decimal("5.00")  # BR-2; the maximum is limit_policy.single_limit
    commission_rate: Decimal = Decimal("0.40")  # BR-7
    velocity_max_payments: int = 5  # BR-8
    velocity_window_seconds: int = 60  # BR-8
    velocity_block_minutes: int = 10  # BR-8
    biller_timeout_seconds: int = 10  # BR-9; a biller row may override it
    unknown_retry_minutes: tuple[int, ...] = (1, 5, 15)  # BR-10
    notification_max_retries: int = 3  # BR-11
    inquiry_ttl_minutes: int = 10  # US-09: the preview is short-lived, the bill is re-quoted


@lru_cache
def get_settings() -> Settings:
    return Settings()
