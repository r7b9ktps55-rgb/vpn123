"""Выбор тарифа, локации (если несколько серверов) и способа оплаты."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from bot.config import TARIFFS
from bot.database import repo
from bot.database.db import AsyncSessionLocal
from bot.handlers.promo import get_promo_code_from_state, get_promo_label_from_state
from bot.keyboards.inline import payment_methods, server_picker, tariffs_menu
from bot.services.promo import apply_promo
from bot.utils.texts import PAYMENT_METHOD_MENU, TARIFFS_MENU

router = Router(name="subscription")


async def _show_payment_methods(cq: CallbackQuery, state: FSMContext, code: str) -> None:
    """Финальный экран выбора способа оплаты с учётом промокода."""
    t = TARIFFS.get(code)
    if not t:
        await cq.answer("Тариф не найден", show_alert=True)
        return

    promo_code = await get_promo_code_from_state(state)
    promo_obj = None
    if promo_code:
        async with AsyncSessionLocal() as session:
            promo_obj = await repo.get_active_promo_by_code(session, promo_code)
            if promo_obj and not await repo.promo_applies_to_tariff(promo_obj, code):
                allowed = (promo_obj.applies_to or "").replace(",", ", ")
                await cq.answer(
                    f"Промокод применим только к тарифам: {allowed}", show_alert=True
                )
                promo_obj = None

    discounted = apply_promo(t, promo_obj)

    if discounted.has_discount:
        if discounted.bonus_days > 0:
            extra_line = (
                f"<b>Бонус:</b> +{discounted.bonus_days} дн "
                f"(всего {discounted.days_final} дн вместо {discounted.days_orig})"
            )
        else:
            extra_line = (
                f"<s>{discounted.price_rub_orig} ₽</s> → <b>{discounted.price_rub_final} ₽</b> "
                f"(скидка {discounted.discount_amount_rub} ₽)"
            )
        text = (
            f"<b>{discounted.label}</b> · {discounted.days_final} дн\n"
            f"{extra_line}\n\n"
            f"Как платим?"
        )
    else:
        text = PAYMENT_METHOD_MENU.format(label=t.label, price_rub=t.price_rub)

    await cq.message.edit_text(text, reply_markup=payment_methods(code))


@router.callback_query(F.data == "buy:menu")
async def buy_menu(cq: CallbackQuery, state: FSMContext) -> None:
    label = await get_promo_label_from_state(state)
    await cq.message.edit_text(TARIFFS_MENU, reply_markup=tariffs_menu(promo_label=label))
    await cq.answer()


@router.callback_query(F.data.startswith("tariff:"))
async def pick_tariff(cq: CallbackQuery, state: FSMContext) -> None:
    code = cq.data.split(":")[1]
    t = TARIFFS.get(code)
    if not t:
        await cq.answer("Тариф не найден", show_alert=True)
        return

    # сбрасываем предыдущий выбор сервера на этот сеанс покупки
    await state.update_data(server_id=None)

    # сколько публичных серверов?
    async with AsyncSessionLocal() as session:
        visible = await repo.list_visible_servers(session)

    # 0–1 публичный сервер → пропускаем выбор локации
    if len(visible) <= 1:
        await _show_payment_methods(cq, state, code)
        await cq.answer()
        return

    # >1 публичный сервер — даём пользователю выбор
    await cq.message.edit_text(
        f"<b>{t.label}</b>\n\nВыбери локацию подключения:",
        reply_markup=server_picker(visible, code),
    )
    await cq.answer()


@router.callback_query(F.data.startswith("srv:"))
async def pick_server(cq: CallbackQuery, state: FSMContext) -> None:
    """Юзер выбрал локацию (или авто). Сохраняем в state и переходим к оплате."""
    parts = cq.data.split(":")
    if len(parts) < 3:
        await cq.answer("Не понял выбор", show_alert=True)
        return
    sid_raw, code = parts[1], parts[2]

    server_id: int | None
    if sid_raw == "auto":
        server_id = None  # авто-балансировка
    else:
        try:
            server_id = int(sid_raw)
        except ValueError:
            await cq.answer("Не понял выбор", show_alert=True)
            return

    await state.update_data(server_id=server_id)
    await _show_payment_methods(cq, state, code)
    await cq.answer()
