"""Точка входа. Запуск: `python -m bot.main`"""
from __future__ import annotations

import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from bot.config import settings
from bot.database.db import init_db
from bot.handlers import admin, payments, profile, promo, start, subscription
from bot.services.scheduler import setup_scheduler


def setup_logging() -> None:
    logging.basicConfig(
        level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        stream=sys.stdout,
    )


async def main() -> None:
    setup_logging()
    logging.info("init DB…")
    await init_db()

    bot = Bot(
        token=settings.BOT_TOKEN,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()

    dp.include_router(start.router)
    dp.include_router(promo.router)        # промокоды (имеет FSM-state)
    dp.include_router(subscription.router)
    dp.include_router(payments.router)
    dp.include_router(profile.router)
    dp.include_router(admin.router)

    scheduler = setup_scheduler(bot)
    scheduler.start()
    logging.info("scheduler запущен")

    try:
        me = await bot.get_me()
        logging.info("Бот запущен: @%s (%s)", me.username, me.id)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        scheduler.shutdown(wait=False)
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logging.info("stopped")
