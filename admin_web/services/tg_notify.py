"""Отправка уведомлений в Telegram из веб-админки.

Веб-админка работает в отдельном процессе и не имеет доступа к aiogram-инстансу
бота. Поэтому шлём напрямую через HTTP API Telegram, используя BOT_TOKEN из настроек.

Все функции — асинхронные и безопасные: никогда не бросают исключение наружу,
ошибки только логируются. Это сделано чтобы любая операция в админке (продление,
бан, freeze) НЕ ломалась если у юзера, скажем, заблокирован бот.
"""
from __future__ import annotations

import logging

import httpx

from bot.config import settings

logger = logging.getLogger(__name__)


async def send_user_message(
    tg_id: int,
    text: str,
    *,
    parse_mode: str | None = "HTML",
    disable_preview: bool = True,
    timeout: float = 10.0,
) -> bool:
    """Отправить сообщение юзеру по tg_id. Возвращает True/False.
    Никогда не пробрасывает исключения дальше — только логирует."""
    token = (settings.BOT_TOKEN or "").strip()
    if not token or not tg_id:
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload: dict = {
        "chat_id": tg_id,
        "text": text,
        "disable_web_page_preview": disable_preview,
    }
    if parse_mode:
        payload["parse_mode"] = parse_mode

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.post(url, data=payload)
        if r.status_code == 200:
            return True
        # 403 — бот заблокирован юзером, это норма, тихо
        if r.status_code == 403:
            logger.info("user %s blocked bot (403)", tg_id)
            return False
        logger.warning("tg sendMessage %s: HTTP %s — %s", tg_id, r.status_code, r.text[:200])
        return False
    except Exception:
        logger.exception("tg sendMessage %s failed", tg_id)
        return False
