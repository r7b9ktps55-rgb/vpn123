"""YooKassa — оплата картами РФ."""
from __future__ import annotations

import logging
import uuid
from typing import Any

from bot.config import settings

logger = logging.getLogger(__name__)

try:
    from yookassa import Configuration, Payment as YooPayment
    _YK_IMPORTED = True
except Exception:  # pragma: no cover
    _YK_IMPORTED = False


class YooKassaClient:
    def __init__(self) -> None:
        self._configured = False

    @property
    def enabled(self) -> bool:
        return _YK_IMPORTED and bool(settings.YOOKASSA_SHOP_ID and settings.YOOKASSA_SECRET_KEY)

    def _configure(self) -> None:
        if self._configured or not self.enabled:
            return
        Configuration.account_id = settings.YOOKASSA_SHOP_ID
        Configuration.secret_key = settings.YOOKASSA_SECRET_KEY
        self._configured = True

    async def create_payment(self, *, amount_rub: int, description: str, payload: str) -> dict:
        import asyncio
        if not self.enabled:
            raise RuntimeError("YooKassa не сконфигурирована")

        def _sync() -> Any:
            self._configure()
            return YooPayment.create(
                {
                    "amount": {"value": f"{amount_rub}.00", "currency": "RUB"},
                    "confirmation": {
                        "type": "redirect",
                        "return_url": f"https://t.me/{settings.BOT_USERNAME}",
                    },
                    "capture": True,
                    "description": description[:128],
                    "metadata": {"payload": payload},
                },
                uuid.uuid4().hex,
            )

        payment = await asyncio.to_thread(_sync)
        return {
            "id": payment.id,
            "status": payment.status,
            "pay_url": payment.confirmation.confirmation_url,
        }

    async def get_payment(self, payment_id: str) -> dict | None:
        import asyncio
        if not self.enabled:
            return None

        def _sync() -> Any:
            self._configure()
            return YooPayment.find_one(payment_id)

        p = await asyncio.to_thread(_sync)
        if not p:
            return None
        return {"id": p.id, "status": p.status, "paid": p.paid}


yookassa_client = YooKassaClient()
