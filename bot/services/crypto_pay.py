"""Клиент CryptoBot Pay API (https://help.crypt.bot/crypto-pay-api)."""
from __future__ import annotations

import logging
from typing import Any

import httpx

from bot.config import settings

logger = logging.getLogger(__name__)


class CryptoPay:
    BASE_MAIN = "https://pay.crypt.bot/api"
    BASE_TEST = "https://testnet-pay.crypt.bot/api"

    def __init__(self) -> None:
        self.token = settings.CRYPTO_PAY_TOKEN
        self.base = self.BASE_TEST if settings.CRYPTO_PAY_TESTNET else self.BASE_MAIN

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    async def _call(self, method: str, **params: Any) -> dict:
        if not self.enabled:
            raise RuntimeError("CRYPTO_PAY_TOKEN не задан")
        headers = {"Crypto-Pay-API-Token": self.token}
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.post(f"{self.base}/{method}", json=params, headers=headers)
            data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"CryptoPay {method} error: {data}")
        return data["result"]

    async def create_invoice(self, *, amount_usd: float, payload: str, description: str) -> dict:
        """Создаёт инвойс в USDT. Возвращает {invoice_id, pay_url, bot_invoice_url, ...}."""
        return await self._call(
            "createInvoice",
            currency_type="crypto",
            asset="USDT",
            amount=f"{amount_usd:.2f}",
            description=description[:1024],
            payload=payload[:4096],
            allow_comments=False,
            allow_anonymous=True,
            paid_btn_name="callback",
            paid_btn_url=f"https://t.me/{settings.BOT_USERNAME}",
        )

    async def get_invoice(self, invoice_id: int) -> dict | None:
        res = await self._call("getInvoices", invoice_ids=[invoice_id])
        items = res.get("items", [])
        return items[0] if items else None


crypto_pay = CryptoPay()
