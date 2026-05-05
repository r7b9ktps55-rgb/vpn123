"""Хэндлер промокодов: ввод, валидация, хранение в FSM-стейте."""
from __future__ import annotations

import logging

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from bot.database import repo
from bot.database.db import AsyncSessionLocal
from bot.database.models import PromoKind
from bot.keyboards.inline import tariffs_menu
from bot.utils.texts import TARIFFS_MENU

logger = logging.getLogger(__name__)
router = Router(name="promo")


class PromoState(StatesGroup):
    waiting_code = State()


# ----- helpers -----

def _promo_label(promo) -> str:
    """Короткое описание для меню — '−10%' / '+30 дней' / '−100 ₽'."""
    kind = (promo.kind or "").lower()
    if kind == PromoKind.PERCENT.value:
        return f"−{promo.value}%"
    if kind == PromoKind.DAYS.value:
        return f"+{promo.value} дн"
    if kind == PromoKind.FIXED_RUB.value:
        return f"−{promo.value} ₽"
    return promo.code


async def get_promo_label_from_state(state: FSMContext) -> str | None:
    data = await state.get_data()
    return data.get("promo_label")


async def get_promo_code_from_state(state: FSMContext) -> str | None:
    data = await state.get_data()
    return data.get("promo_code")


# ----- callbacks -----

@router.callback_query(F.data == "promo:enter")
async def promo_enter(cq: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(PromoState.waiting_code)
    await cq.message.answer(
        "🎟 Введи промокод сообщением (одна строка, без пробелов).\n"
        "Чтобы отменить — нажми «« Назад» ниже.",
    )
    await cq.answer()


@router.callback_query(F.data == "promo:clear")
async def promo_clear(cq: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    data.pop("promo_code", None)
    data.pop("promo_label", None)
    await state.set_data(data)
    await cq.message.edit_text(TARIFFS_MENU, reply_markup=tariffs_menu())
    await cq.answer("Промокод сброшен")


@router.message(StateFilter(PromoState.waiting_code), F.text)
async def promo_submit(message: Message, state: FSMContext) -> None:
    raw = (message.text or "").strip()
    code = raw.split()[0].upper() if raw else ""

    # выходим из ожидания кода в любом случае
    await state.set_state(None)

    if not code or len(code) > 32:
        await message.answer(
            "Не похоже на промокод. Попробуй ещё раз через меню «🎟 Ввести промокод».",
            reply_markup=tariffs_menu(),
        )
        return

    async with AsyncSessionLocal() as session:
        promo = await repo.get_active_promo_by_code(session, code)
        if not promo:
            await message.answer(
                f"❌ Промокод <code>{code}</code> не найден или истёк.",
                reply_markup=tariffs_menu(),
            )
            return

        # лимит на одного юзера
        user, _ = await repo.get_or_create_user(
            session, tg_id=message.from_user.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
            language_code=message.from_user.language_code,
        )
        used = await repo.count_user_redemptions(session, promo.id, user.id)
        if promo.max_uses_per_user and used >= promo.max_uses_per_user:
            await message.answer(
                f"❌ Этот промокод уже использован тобой максимум раз ({promo.max_uses_per_user}).",
                reply_markup=tariffs_menu(),
            )
            return

    # сохраняем в стейт
    label = _promo_label(promo)
    desc = (promo.description or "").strip()
    await state.update_data(promo_code=promo.code, promo_label=label)

    extra = f"\n<i>{desc}</i>" if desc else ""
    await message.answer(
        f"✅ Промокод применён: <b>{label}</b>{extra}\n\nВыбери тариф:",
        reply_markup=tariffs_menu(promo_label=label),
    )
