"""Конфигурация бота — читает .env через pydantic-settings."""
from __future__ import annotations

from pathlib import Path
from typing import List

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Tariff:
    """Тариф подписки."""

    def __init__(self, code: str, label: str, days: int, price_rub: int, price_stars: int, price_usd: float):
        self.code = code
        self.label = label
        self.days = days
        self.price_rub = price_rub
        self.price_stars = price_stars
        self.price_usd = price_usd


# Базовые тарифы. Редактируй свободно — всё остальное подхватит автоматически.
TARIFFS: dict[str, Tariff] = {
    "1m": Tariff("1m", "1 месяц",   30,  199, 100,  2.2),
    "3m": Tariff("3m", "3 месяца",  90,  499, 250,  5.5),
    "6m": Tariff("6m", "6 месяцев", 180, 899, 450,  9.9),
    "12m": Tariff("12m", "12 месяцев", 365, 1499, 750, 16.5),
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Telegram
    BOT_TOKEN: str
    ADMIN_IDS: str = ""
    BOT_USERNAME: str = "ondollar_bot"

    # VPN сервер
    VPN_HOST: str
    VPN_SSH_PORT: int = 22
    VPN_SSH_USER: str = "root"
    VPN_SSH_KEY_PATH: str = ""
    VPN_SSH_PASSWORD: str = ""

    AWG_CONFIG_PATH: str = "/etc/amnezia/amneziawg/awg0.conf"
    AWG_INTERFACE: str = "awg0"
    AWG_ENDPOINT: str = ""
    AWG_CLIENT_DNS: str = "1.1.1.1, 1.0.0.1"

    # База
    DATABASE_URL: str = "sqlite+aiosqlite:///./vpn_bot.db"

    # Триал
    TRIAL_DAYS: int = 3

    # Реферальная программа: сколько дней получает реферер и приглашённый
    # при первой оплате приглашённого. 0 = программа выключена.
    REFERRAL_BONUS_DAYS: int = 14

    # Платежи
    CRYPTO_PAY_TOKEN: str = ""
    CRYPTO_PAY_TESTNET: bool = False
    YOOKASSA_SHOP_ID: str = ""
    YOOKASSA_SECRET_KEY: str = ""

    # Веб-админка
    ADMIN_WEB_USER: str = "admin"
    ADMIN_WEB_PASSWORD: str = ""
    ADMIN_WEB_SECRET_KEY: str = "change-me-to-random-64-char-string"
    ADMIN_WEB_HOST: str = "127.0.0.1"
    ADMIN_WEB_PORT: int = 8080
    # 2FA: пусто = выключено. Если заполнено — на /login будет требоваться 6-значный код.
    # Сгенерировать: python scripts/gen_totp.py
    ADMIN_WEB_TOTP_SECRET: str = ""

    LOG_LEVEL: str = "INFO"

    @field_validator("ADMIN_IDS")
    @classmethod
    def _strip_admin_ids(cls, v: str) -> str:
        return v.replace(" ", "")

    @property
    def admin_ids(self) -> List[int]:
        if not self.ADMIN_IDS:
            return []
        return [int(x) for x in self.ADMIN_IDS.split(",") if x.strip()]

    @property
    def endpoint(self) -> str:
        """Если AWG_ENDPOINT не задан — собираем из VPN_HOST:51820."""
        return self.AWG_ENDPOINT or f"{self.VPN_HOST}:51820"

    def tariff(self, code: str) -> Tariff | None:
        return TARIFFS.get(code)


settings = Settings()  # type: ignore[call-arg]

# Корень проекта (удобно для относительных путей)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
