"""Фоновые задачи: проверка истёкших подписок, напоминания."""
from __future__ import annotations

import logging

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from bot.database import repo
from bot.database.db import AsyncSessionLocal
from bot.keyboards.inline import tariffs_menu
from bot.services.key_manager import disable_user_keys
from bot.utils.texts import REMINDER_1D, REMINDER_3D, SUB_EXPIRED, fmt_expires

logger = logging.getLogger(__name__)


async def check_expired(bot: Bot) -> None:
    async with AsyncSessionLocal() as session:
        expired = await repo.deactivate_expired(session)
        for sub in expired:
            # загрузим юзера отдельным запросом, чтобы отвязанный инстанс не путал
            user = await session.get(type(sub.user), sub.user_id) if hasattr(sub, "user") else None
            from bot.database.models import User
            if not user:
                user = await session.get(User, sub.user_id)
            if not user:
                continue
            try:
                await disable_user_keys(session, user)
            except Exception:
                logger.exception("disable_user_keys для %s не сработало", user.tg_id)
            try:
                await bot.send_message(user.tg_id, SUB_EXPIRED, reply_markup=tariffs_menu())
            except Exception:
                logger.warning("не смог уведомить %s об истечении", user.tg_id)


async def send_reminders(bot: Bot) -> None:
    from bot.database.models import User
    async with AsyncSessionLocal() as session:
        # 3 дня до
        for sub in await repo.subscriptions_needing_reminder(session, days_left=3):
            user = await session.get(User, sub.user_id)
            if not user:
                continue
            try:
                await bot.send_message(
                    user.tg_id,
                    REMINDER_3D.format(days=3),
                    reply_markup=tariffs_menu(),
                )
                sub.reminder_3d_sent = True
                await session.commit()
            except Exception:
                logger.warning("не смог напомнить 3d юзеру %s", user.tg_id)

        # 1 день до
        for sub in await repo.subscriptions_needing_reminder(session, days_left=1):
            user = await session.get(User, sub.user_id)
            if not user:
                continue
            try:
                await bot.send_message(
                    user.tg_id,
                    REMINDER_1D,
                    reply_markup=tariffs_menu(),
                )
                sub.reminder_1d_sent = True
                await session.commit()
            except Exception:
                logger.warning("не смог напомнить 1d юзеру %s", user.tg_id)


def setup_scheduler(bot: Bot) -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone="UTC")
    # каждые 5 минут — проверяем истёкшие
    scheduler.add_job(check_expired, "interval", minutes=5, args=[bot], id="check_expired")
    # раз в час — напоминания
    scheduler.add_job(send_reminders, "interval", hours=1, args=[bot], id="send_reminders")
    return scheduler
