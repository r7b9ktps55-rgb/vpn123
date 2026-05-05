"""Профиль, список ключей, выдача нового ключа, реферальная программа."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.types import BufferedInputFile, CallbackQuery

from bot.config import settings
from bot.database import repo
from bot.database.db import AsyncSessionLocal
from bot.keyboards.inline import back_to_main, keys_kb
from bot.services.key_manager import issue_key_for_user, make_qr_png, rebuild_conf_text
from bot.utils.texts import PROFILE, REFERRAL_INFO, fmt_expires

logger = logging.getLogger(__name__)
router = Router(name="profile")


@router.callback_query(F.data == "profile:sub")
async def profile_sub(cq: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        user, _ = await repo.get_or_create_user(session, tg_id=cq.from_user.id)
        sub = await repo.get_active_subscription(session, user.id)
        keys = await repo.get_user_keys(session, user.id)

    text = PROFILE.format(
        tg_id=cq.from_user.id,
        status="✅ активна" if sub else "⛔ неактивна",
        expires=fmt_expires(sub.expires_at) if sub else "—",
        keys=len(keys),
    )
    await cq.message.edit_text(text, reply_markup=back_to_main())
    await cq.answer()


@router.callback_query(F.data == "profile:keys")
async def profile_keys(cq: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        user, _ = await repo.get_or_create_user(session, tg_id=cq.from_user.id)
        keys = await repo.get_user_keys(session, user.id)
    if not keys:
        await cq.message.edit_text(
            "У тебя пока нет ключей. Нажми «Новый ключ», чтобы выпустить.",
            reply_markup=keys_kb([]),
        )
    else:
        await cq.message.edit_text(
            f"🔑 Твои ключи ({len(keys)}):\nВыбери, чтобы получить .conf и QR.",
            reply_markup=keys_kb(keys),
        )
    await cq.answer()


@router.callback_query(F.data == "key:new")
async def key_new(cq: CallbackQuery) -> None:
    async with AsyncSessionLocal() as session:
        user, _ = await repo.get_or_create_user(session, tg_id=cq.from_user.id)
        sub = await repo.get_active_subscription(session, user.id)
        if not sub:
            await cq.answer("Нужна активная подписка", show_alert=True)
            return
        try:
            _, conf_text = await issue_key_for_user(session, user)
        except Exception:
            logger.exception("issue_key failed")
            await cq.answer("Не удалось связаться с сервером, попробуй позже", show_alert=True)
            return

    await cq.message.answer_document(
        BufferedInputFile(conf_text.encode("utf-8"), filename="amneziavpn.conf"),
        caption="📄 Новый конфиг готов",
    )
    await cq.message.answer_photo(
        BufferedInputFile(make_qr_png(conf_text), filename="qr.png"),
        caption="📱 QR-код",
    )
    await cq.answer("Готово ✅")


@router.callback_query(F.data == "ref:menu")
async def referral_menu(cq: CallbackQuery) -> None:
    if settings.REFERRAL_BONUS_DAYS <= 0:
        await cq.answer("Реферальная программа выключена", show_alert=True)
        return
    async with AsyncSessionLocal() as session:
        user, _ = await repo.get_or_create_user(session, tg_id=cq.from_user.id)
        invited = await repo.count_referrals(session, user.id)
        paid = await repo.count_paid_referrals(session, user.id)
        days_earned = await repo.total_referral_days_earned(session, user.id)

    link = f"https://t.me/{settings.BOT_USERNAME}?start=ref_{cq.from_user.id}"
    text = REFERRAL_INFO.format(
        link=link,
        bonus=settings.REFERRAL_BONUS_DAYS,
        invited=invited,
        paid=paid,
        days_earned=days_earned,
    )
    await cq.message.edit_text(text, reply_markup=back_to_main(), disable_web_page_preview=True)
    await cq.answer()


@router.callback_query(F.data.startswith("key:show:"))
async def key_show(cq: CallbackQuery) -> None:
    key_id = int(cq.data.split(":")[-1])
    async with AsyncSessionLocal() as session:
        user, _ = await repo.get_or_create_user(session, tg_id=cq.from_user.id)
        keys = await repo.get_user_keys(session, user.id)
        key = next((k for k in keys if k.id == key_id), None)
        if not key:
            await cq.answer("Ключ не найден", show_alert=True)
            return
        conf_text = await rebuild_conf_text(session, key)

    await cq.message.answer_document(
        BufferedInputFile(conf_text.encode("utf-8"), filename=f"{key.name}.conf"),
        caption=f"📄 {key.name}",
    )
    await cq.message.answer_photo(
        BufferedInputFile(make_qr_png(conf_text), filename="qr.png"),
        caption="📱 QR",
    )
    await cq.answer()
