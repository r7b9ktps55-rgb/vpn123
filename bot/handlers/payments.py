"""Хэндлеры оплаты: Telegram Stars, CryptoBot, YooKassa."""
from __future__ import annotations

import logging

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    CallbackQuery,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
)

from bot.config import TARIFFS, settings
from bot.database import repo
from bot.database.db import AsyncSessionLocal
from bot.database.models import PaymentMethod, PaymentStatus, PromoCode
from bot.handlers.promo import get_promo_code_from_state
from bot.keyboards.inline import back_to_main, crypto_invoice_kb, yookassa_invoice_kb
from bot.services.crypto_pay import crypto_pay
from bot.services.key_manager import enable_user_keys, issue_key_for_user, make_qr_png
from bot.services.promo import apply_promo
from bot.services.yookassa_pay import yookassa_client
from bot.utils.texts import CRYPTO_INVOICE, SUB_EXTENDED, YOOKASSA_INVOICE, fmt_expires

logger = logging.getLogger(__name__)
router = Router(name="payments")


async def _resolve_promo(session, state: FSMContext, tariff_code: str) -> PromoCode | None:
    """Достаёт промокод из FSM-стейта, проверяет валидность и применимость к тарифу."""
    code = await get_promo_code_from_state(state)
    if not code:
        return None
    promo = await repo.get_active_promo_by_code(session, code)
    if not promo:
        return None
    if not await repo.promo_applies_to_tariff(promo, tariff_code):
        return None
    return promo


async def _clear_promo_state(state: FSMContext) -> None:
    data = await state.get_data()
    data.pop("promo_code", None)
    data.pop("promo_label", None)
    data.pop("server_id", None)
    await state.set_data(data)


async def _server_from_state(state: FSMContext) -> int | None:
    """Возвращает server_id из FSM-state. None = авто-балансировка."""
    data = await state.get_data()
    sid = data.get("server_id")
    if sid is None:
        return None
    try:
        return int(sid)
    except (TypeError, ValueError):
        return None


async def _maybe_grant_referral_bonus(
    bot: Bot,
    session,
    user,
    payment,
) -> None:
    """Если у юзера есть реферер и бонус ещё не начислялся — добавляет дни обоим
    и шлёт уведомления. Безопасно вызывать после ЛЮБОЙ успешной оплаты."""
    days = settings.REFERRAL_BONUS_DAYS
    if days <= 0:
        return
    try:
        referrer, reward = await repo.apply_referral_reward(session, user, payment, days)
    except Exception:
        logger.exception("apply_referral_reward")
        return
    if not referrer or not reward:
        return

    # уведомляем приглашённого
    try:
        await bot.send_message(
            user.tg_id,
            f"🎁 Тебе начислено <b>+{days} бонусных дней</b> за переход по реферальной ссылке. "
            "Спасибо!",
        )
    except Exception:
        logger.warning("не смог уведомить referred %s", user.tg_id)

    # уведомляем реферера
    try:
        invited_label = "@" + user.username if user.username else (user.first_name or f"id{user.tg_id}")
        await bot.send_message(
            referrer.tg_id,
            f"🎉 Твой реферал <b>{invited_label}</b> оплатил подписку!\n"
            f"Тебе начислено <b>+{days} дней</b> к подписке.",
        )
    except Exception:
        logger.warning("не смог уведомить referrer %s", referrer.tg_id)


# ============ Telegram Stars ============

@router.callback_query(F.data.startswith("pay:stars:"))
async def pay_stars(cq: CallbackQuery, bot: Bot, state: FSMContext) -> None:
    code = cq.data.split(":")[-1]
    t = TARIFFS.get(code)
    if not t:
        await cq.answer("Тариф не найден", show_alert=True)
        return

    async with AsyncSessionLocal() as session:
        promo = await _resolve_promo(session, state, code)

    discounted = apply_promo(t, promo)

    promo_code = promo.code if promo else ""
    payload = f"stars:{t.code}:{promo_code}"

    prices = [LabeledPrice(label=discounted.label, amount=discounted.price_stars_final)]
    await bot.send_invoice(
        chat_id=cq.from_user.id,
        title=f"Подписка · {discounted.label}",
        description=f"VPN-подписка на {discounted.days_final} дн. в боте @{settings.BOT_USERNAME}",
        payload=payload,
        provider_token="",  # для Stars — пусто
        currency="XTR",
        prices=prices,
        start_parameter=f"sub-{t.code}",
    )
    await cq.answer()


@router.pre_checkout_query()
async def pre_checkout(pcq: PreCheckoutQuery, bot: Bot) -> None:
    # Всегда ок — мы уже проверили тариф при отправке инвойса
    await bot.answer_pre_checkout_query(pcq.id, ok=True)


@router.message(F.successful_payment)
async def stars_paid(message: Message, state: FSMContext, bot: Bot) -> None:
    sp = message.successful_payment
    payload = sp.invoice_payload  # 'stars:<code>:<promo?>'
    parts = payload.split(":")
    if len(parts) < 2 or parts[0] != "stars":
        logger.warning("некорректный payload: %s", payload)
        return
    code = parts[1]
    promo_code_str = parts[2] if len(parts) > 2 else ""

    t = TARIFFS.get(code)
    if not t:
        return

    async with AsyncSessionLocal() as session:
        user, _ = await repo.get_or_create_user(session, tg_id=message.from_user.id)

        # достанем промокод (если был при оплате)
        promo = None
        if promo_code_str:
            promo = await repo.get_active_promo_by_code(session, promo_code_str)
            if promo and not await repo.promo_applies_to_tariff(promo, code):
                promo = None
        discounted = apply_promo(t, promo)

        payment = await repo.create_payment(
            session,
            user_id=user.id,
            tariff_code=code,
            method=PaymentMethod.STARS.value,
            amount=sp.total_amount,
            currency="XTR",
            external_id=sp.telegram_payment_charge_id,
        )
        if promo:
            payment.promo_code = promo.code
            await session.commit()
        await repo.mark_payment_paid(session, payment)

        sub = await repo.extend_subscription(session, user, code, discounted.days_final)

        # запись о применении промокода
        if promo:
            try:
                await repo.record_promo_redemption(
                    session,
                    promo=promo,
                    user_id=user.id,
                    payment_id=payment.id,
                    discount_amount=(discounted.price_stars_orig - discounted.price_stars_final) or None,
                    bonus_days=discounted.bonus_days or None,
                    tariff_code=code,
                )
            except Exception:
                logger.exception("record_promo_redemption (stars)")

        # если ключей не было — выпустим сразу (на выбранном сервере, если есть)
        keys = await repo.get_user_keys(session, user.id)
        chosen_sid = await _server_from_state(state)
        if not keys:
            try:
                _, conf_text = await issue_key_for_user(session, user, server_id=chosen_sid)
                from aiogram.types import BufferedInputFile
                await message.answer_document(
                    BufferedInputFile(conf_text.encode("utf-8"), filename="amneziavpn.conf"),
                    caption="📄 Твой конфиг",
                )
                await message.answer_photo(
                    BufferedInputFile(make_qr_png(conf_text), filename="qr.png"),
                    caption="📱 QR",
                )
            except Exception:
                logger.exception("issue_key after stars")
        else:
            # если были выключены — включим назад
            if not any(k.is_active for k in keys):
                await enable_user_keys(session, user)

        # реферальный бонус (за первую оплату приглашённого)
        await _maybe_grant_referral_bonus(bot, session, user, payment)

    await _clear_promo_state(state)
    await message.answer(SUB_EXTENDED.format(expires=fmt_expires(sub.expires_at)), reply_markup=back_to_main())


# ============ CryptoBot ============

@router.callback_query(F.data.startswith("pay:crypto:"))
async def pay_crypto(cq: CallbackQuery, state: FSMContext) -> None:
    if not crypto_pay.enabled:
        await cq.answer("CryptoBot пока не подключён", show_alert=True)
        return
    code = cq.data.split(":")[-1]
    t = TARIFFS.get(code)
    if not t:
        await cq.answer("Тариф не найден", show_alert=True)
        return

    async with AsyncSessionLocal() as session:
        promo = await _resolve_promo(session, state, code)
        discounted = apply_promo(t, promo)

        user, _ = await repo.get_or_create_user(session, tg_id=cq.from_user.id)
        payment = await repo.create_payment(
            session,
            user_id=user.id,
            tariff_code=code,
            method=PaymentMethod.CRYPTO.value,
            amount=int(discounted.price_usd_final * 100),
            currency="USDT",
        )
        if promo:
            payment.promo_code = promo.code
            await session.commit()
        payload = f"crypto:{payment.id}:{code}"
        try:
            invoice = await crypto_pay.create_invoice(
                amount_usd=discounted.price_usd_final,
                payload=payload,
                description=f"VPN подписка {discounted.label}",
            )
        except Exception:
            logger.exception("create_invoice failed")
            await cq.answer("Не удалось создать счёт, попробуй позже", show_alert=True)
            return
        payment.external_id = str(invoice["invoice_id"])
        await session.commit()

    await cq.message.edit_text(
        CRYPTO_INVOICE.format(label=discounted.label, amount=f"{discounted.price_usd_final:.2f}"),
        reply_markup=crypto_invoice_kb(invoice["bot_invoice_url"], payment.id),
    )
    await cq.answer()


@router.callback_query(F.data.startswith("check:crypto:"))
async def check_crypto(cq: CallbackQuery, state: FSMContext) -> None:
    payment_id = int(cq.data.split(":")[-1])
    async with AsyncSessionLocal() as session:
        # ищем платёж
        from sqlalchemy import select
        from bot.database.models import Payment

        payment = (await session.execute(select(Payment).where(Payment.id == payment_id))).scalar_one_or_none()
        if not payment or not payment.external_id:
            await cq.answer("Платёж не найден", show_alert=True)
            return
        if payment.status == PaymentStatus.PAID.value:
            await cq.answer("Уже оплачено ✅", show_alert=True)
            return

        try:
            inv = await crypto_pay.get_invoice(int(payment.external_id))
        except Exception:
            logger.exception("get_invoice")
            await cq.answer("Сервис оплаты недоступен, попробуй через минуту", show_alert=True)
            return

        if not inv or inv.get("status") != "paid":
            await cq.answer("Пока не вижу оплату. Подожди ~30 сек и проверь ещё раз.", show_alert=True)
            return

        user, _ = await repo.get_or_create_user(session, tg_id=cq.from_user.id)
        t = TARIFFS.get(payment.tariff_code)
        if not t:
            await cq.answer("Тариф удалён", show_alert=True)
            return

        promo = None
        if payment.promo_code:
            promo = await repo.get_active_promo_by_code(session, payment.promo_code)
            if promo and not await repo.promo_applies_to_tariff(promo, t.code):
                promo = None
        discounted = apply_promo(t, promo)

        await repo.mark_payment_paid(session, payment)
        sub = await repo.extend_subscription(session, user, t.code, discounted.days_final)

        if promo:
            try:
                await repo.record_promo_redemption(
                    session,
                    promo=promo,
                    user_id=user.id,
                    payment_id=payment.id,
                    discount_amount=int((discounted.price_usd_orig - discounted.price_usd_final) * 100) or None,
                    bonus_days=discounted.bonus_days or None,
                    tariff_code=t.code,
                )
            except Exception:
                logger.exception("record_promo_redemption (crypto)")

        keys = await repo.get_user_keys(session, user.id)
        chosen_sid = await _server_from_state(state)
        if not keys:
            _, conf_text = await issue_key_for_user(session, user, server_id=chosen_sid)
            from aiogram.types import BufferedInputFile
            await cq.message.answer_document(
                BufferedInputFile(conf_text.encode("utf-8"), filename="amneziavpn.conf"),
                caption="📄 Конфиг",
            )
            await cq.message.answer_photo(
                BufferedInputFile(make_qr_png(conf_text), filename="qr.png"),
                caption="📱 QR",
            )
        elif not any(k.is_active for k in keys):
            await enable_user_keys(session, user)

    await _clear_promo_state(state)
    await cq.message.answer(
        SUB_EXTENDED.format(expires=fmt_expires(sub.expires_at)), reply_markup=back_to_main()
    )
    await cq.answer("Оплата подтверждена ✅")


# ============ YooKassa ============

@router.callback_query(F.data.startswith("pay:yookassa:"))
async def pay_yk(cq: CallbackQuery, state: FSMContext) -> None:
    if not yookassa_client.enabled:
        await cq.answer("YooKassa пока не подключена", show_alert=True)
        return
    code = cq.data.split(":")[-1]
    t = TARIFFS.get(code)
    if not t:
        await cq.answer("Тариф не найден", show_alert=True)
        return

    async with AsyncSessionLocal() as session:
        promo = await _resolve_promo(session, state, code)
        discounted = apply_promo(t, promo)

        user, _ = await repo.get_or_create_user(session, tg_id=cq.from_user.id)
        payment = await repo.create_payment(
            session,
            user_id=user.id,
            tariff_code=code,
            method=PaymentMethod.YOOKASSA.value,
            amount=discounted.price_rub_final * 100,
            currency="RUB",
        )
        if promo:
            payment.promo_code = promo.code
            await session.commit()
        payload = f"yookassa:{payment.id}:{code}"
        try:
            yk = await yookassa_client.create_payment(
                amount_rub=discounted.price_rub_final,
                description=f"VPN {discounted.label} (tg:{cq.from_user.id})",
                payload=payload,
            )
        except Exception:
            logger.exception("yookassa create_payment")
            await cq.answer("Не удалось создать счёт", show_alert=True)
            return
        payment.external_id = yk["id"]
        await session.commit()

    await cq.message.edit_text(
        YOOKASSA_INVOICE.format(label=discounted.label, amount=discounted.price_rub_final),
        reply_markup=yookassa_invoice_kb(yk["pay_url"], payment.id),
    )
    await cq.answer()


@router.callback_query(F.data.startswith("check:yookassa:"))
async def check_yk(cq: CallbackQuery, state: FSMContext) -> None:
    payment_id = int(cq.data.split(":")[-1])
    async with AsyncSessionLocal() as session:
        from sqlalchemy import select
        from bot.database.models import Payment

        payment = (await session.execute(select(Payment).where(Payment.id == payment_id))).scalar_one_or_none()
        if not payment or not payment.external_id:
            await cq.answer("Платёж не найден", show_alert=True)
            return
        if payment.status == PaymentStatus.PAID.value:
            await cq.answer("Уже оплачено ✅", show_alert=True)
            return

        info = await yookassa_client.get_payment(payment.external_id)
        if not info or not info.get("paid"):
            await cq.answer("Пока не вижу оплату, попробуй ещё раз через минуту", show_alert=True)
            return

        user, _ = await repo.get_or_create_user(session, tg_id=cq.from_user.id)
        t = TARIFFS.get(payment.tariff_code)
        if not t:
            await cq.answer("Тариф удалён", show_alert=True)
            return

        promo = None
        if payment.promo_code:
            promo = await repo.get_active_promo_by_code(session, payment.promo_code)
            if promo and not await repo.promo_applies_to_tariff(promo, t.code):
                promo = None
        discounted = apply_promo(t, promo)

        await repo.mark_payment_paid(session, payment)
        sub = await repo.extend_subscription(session, user, t.code, discounted.days_final)

        if promo:
            try:
                await repo.record_promo_redemption(
                    session,
                    promo=promo,
                    user_id=user.id,
                    payment_id=payment.id,
                    discount_amount=(discounted.price_rub_orig - discounted.price_rub_final) * 100 or None,
                    bonus_days=discounted.bonus_days or None,
                    tariff_code=t.code,
                )
            except Exception:
                logger.exception("record_promo_redemption (yookassa)")

        keys = await repo.get_user_keys(session, user.id)
        chosen_sid = await _server_from_state(state)
        if not keys:
            _, conf_text = await issue_key_for_user(session, user, server_id=chosen_sid)
            from aiogram.types import BufferedInputFile
            await cq.message.answer_document(
                BufferedInputFile(conf_text.encode("utf-8"), filename="amneziavpn.conf"),
                caption="📄 Конфиг",
            )
            await cq.message.answer_photo(
                BufferedInputFile(make_qr_png(conf_text), filename="qr.png"),
                caption="📱 QR",
            )
        elif not any(k.is_active for k in keys):
            await enable_user_keys(session, user)

    await _clear_promo_state(state)
    await cq.message.answer(
        SUB_EXTENDED.format(expires=fmt_expires(sub.expires_at)), reply_markup=back_to_main()
    )
    await cq.answer("Оплата подтверждена ✅")
