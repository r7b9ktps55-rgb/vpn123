"""Инлайн-клавиатуры."""
from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.config import TARIFFS


def main_menu(has_sub: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    if has_sub:
        kb.button(text="🔑 Мой VPN", callback_data="profile:keys")
        kb.button(text="📅 Моя подписка", callback_data="profile:sub")
        kb.button(text="➕ Продлить", callback_data="buy:menu")
    else:
        kb.button(text="🎁 Попробовать бесплатно", callback_data="trial:start")
        kb.button(text="💎 Купить подписку", callback_data="buy:menu")
    kb.button(text="👥 Пригласить друга", callback_data="ref:menu")
    kb.button(text="❓ Помощь", callback_data="help")
    kb.adjust(1)
    return kb.as_markup()


def tariffs_menu(promo_label: str | None = None) -> InlineKeyboardMarkup:
    """Меню тарифов. Если задан promo_label — снизу появляется строка про активный промокод
    и кнопка для его сброса. Если нет — кнопка ввода промокода."""
    kb = InlineKeyboardBuilder()
    for t in TARIFFS.values():
        kb.button(text=f"{t.label} · {t.price_rub} ₽", callback_data=f"tariff:{t.code}")
    if promo_label:
        kb.button(text=f"🎟 Промокод: {promo_label} (×)", callback_data="promo:clear")
    else:
        kb.button(text="🎟 Ввести промокод", callback_data="promo:enter")
    kb.button(text="« Назад", callback_data="back:main")
    kb.adjust(1)
    return kb.as_markup()


def payment_methods(tariff_code: str) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="⭐ Telegram Stars", callback_data=f"pay:stars:{tariff_code}")
    kb.button(text="🪙 CryptoBot (USDT/TON)", callback_data=f"pay:crypto:{tariff_code}")
    kb.button(text="💳 Карта РФ (YooKassa)", callback_data=f"pay:yookassa:{tariff_code}")
    kb.button(text="« Назад", callback_data="buy:menu")
    kb.adjust(1)
    return kb.as_markup()


def server_picker(servers, tariff_code: str) -> InlineKeyboardMarkup:
    """Меню выбора локации перед оплатой. servers — список Server."""
    kb = InlineKeyboardBuilder()
    for s in servers:
        kb.button(text=s.name, callback_data=f"srv:{s.id}:{tariff_code}")
    kb.button(text="🎲 Авто (любой свободный)", callback_data=f"srv:auto:{tariff_code}")
    kb.button(text="« Назад", callback_data="buy:menu")
    kb.adjust(1)
    return kb.as_markup()


def crypto_invoice_kb(pay_url: str, payment_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="💳 Оплатить", url=pay_url)
    kb.button(text="🔄 Проверить оплату", callback_data=f"check:crypto:{payment_id}")
    kb.button(text="« Отмена", callback_data="back:main")
    kb.adjust(1)
    return kb.as_markup()


def yookassa_invoice_kb(pay_url: str, payment_id: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="💳 Оплатить", url=pay_url)
    kb.button(text="🔄 Проверить оплату", callback_data=f"check:yookassa:{payment_id}")
    kb.button(text="« Отмена", callback_data="back:main")
    kb.adjust(1)
    return kb.as_markup()


def back_to_main() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="« В меню", callback_data="back:main")
    return kb.as_markup()


def keys_kb(keys: list) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for k in keys:
        kb.button(text=f"🔑 {k.name[:18]}", callback_data=f"key:show:{k.id}")
    kb.button(text="➕ Новый ключ", callback_data="key:new")
    kb.button(text="« В меню", callback_data="back:main")
    kb.adjust(1)
    return kb.as_markup()
