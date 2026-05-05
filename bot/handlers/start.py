"""/start, триал, основное меню."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import CommandStart, CommandObject
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from bot.config import settings
from bot.database import repo
from bot.database.db import AsyncSessionLocal
from bot.keyboards.inline import main_menu, back_to_main
from bot.services.key_manager import issue_key_for_user, make_qr_png
from bot.utils.texts import (
    TRIAL_ACTIVATED,
    TRIAL_ALREADY_USED,
    WELCOME,
    WELCOME_BACK,
    fmt_expires,
    HELP,
)

logger = logging.getLogger(__name__)
router = Router(name="start")


@router.message(CommandStart())
async def on_start(message: Message, command: CommandObject) -> None:
    # /start ref_<tg_id> — реферал
    ref_tg_id: int | None = None
    if command.args and command.args.startswith("ref_"):
        try:
            ref_tg_id = int(command.args[4:])
        except ValueError:
            ref_tg_id = None

    async with AsyncSessionLocal() as session:
        user, _ = await repo.get_or_create_user(
            session,
            tg_id=message.from_user.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
            language_code=message.from_user.language_code,
            referrer_tg_id=ref_tg_id,
        )
        sub = await repo.get_active_subscription(session, user.id)

    name = message.from_user.first_name or "друг"
    if sub:
        await message.answer(
            WELCOME_BACK.format(name=name, expires=fmt_expires(sub.expires_at)),
            reply_markup=main_menu(has_sub=True),
        )
    else:
        await message.answer(
            WELCOME.format(name=name, bot_username=settings.BOT_USERNAME, trial_days=settings.TRIAL_DAYS),
            reply_markup=main_menu(has_sub=False),
        )


@router.callback_query(F.data == "back:main")
async def back_main(cq: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        user, _ = await repo.get_or_create_user(
            session,
            tg_id=cq.from_user.id,
            username=cq.from_user.username,
            first_name=cq.from_user.first_name,
        )
        sub = await repo.get_active_subscription(session, user.id)
    name = cq.from_user.first_name or "друг"
    text = (
        WELCOME_BACK.format(name=name, expires=fmt_expires(sub.expires_at))
        if sub
        else WELCOME.format(name=name, bot_username=settings.BOT_USERNAME, trial_days=settings.TRIAL_DAYS)
    )
    try:
        await cq.message.edit_text(text, reply_markup=main_menu(has_sub=bool(sub)))
    except Exception:
        await cq.message.answer(text, reply_markup=main_menu(has_sub=bool(sub)))
    await cq.answer()


@router.callback_query(F.data == "trial:start")
async def trial_start(cq: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        user, _ = await repo.get_or_create_user(
            session, tg_id=cq.from_user.id, username=cq.from_user.username, first_name=cq.from_user.first_name
        )

        if user.trial_used:
            from bot.keyboards.inline import tariffs_menu
            await cq.message.edit_text(TRIAL_ALREADY_USED, reply_markup=tariffs_menu())
            await cq.answer()
            return

        sub = await repo.grant_trial(session, user, settings.TRIAL_DAYS)
        try:
            _, conf_text = await issue_key_for_user(session, user)
        except Exception as e:
            logger.exception("не получилось создать ключ")
            await cq.message.answer(
                "⚠️ Не удалось связаться с VPN-сервером. Админ уже уведомлён, попробуй через пару минут."
            )
            await cq.answer()
            return

    await cq.message.answer(
        TRIAL_ACTIVATED.format(days=settings.TRIAL_DAYS, expires=fmt_expires(sub.expires_at)),
        reply_markup=back_to_main(),
    )
    # .conf файлом
    conf_bytes = conf_text.encode("utf-8")
    await cq.message.answer_document(
        BufferedInputFile(conf_bytes, filename="amneziavpn.conf"),
        caption="📄 Твой конфиг",
    )
    # QR
    png = make_qr_png(conf_text)
    await cq.message.answer_photo(
        BufferedInputFile(png, filename="qr.png"),
        caption="📱 QR-код для быстрого импорта",
    )
    await cq.answer("Готово ✅")


@router.callback_query(F.data == "help")
async def help_cb(cq: CallbackQuery) -> None:
    await cq.message.edit_text(HELP, reply_markup=back_to_main(), disable_web_page_preview=True)
    await cq.answer()
