"""Клавиатуры админ-панели."""
from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def admin_main() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="📊 Дашборд", callback_data="adm:dash")
    kb.button(text="👥 Пользователи", callback_data="adm:users")
    kb.button(text="💰 Платежи", callback_data="adm:pays")
    kb.button(text="📢 Рассылка", callback_data="adm:bcast")
    kb.button(text="🛠 Сервер", callback_data="adm:srv")
    kb.button(text="⚙️ Тарифы", callback_data="adm:tariffs")
    kb.button(text="« Закрыть", callback_data="adm:close")
    kb.adjust(2, 2, 2, 1)
    return kb.as_markup()


def users_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🔍 Поиск (id/@username)", callback_data="adm:users:search")
    kb.button(text="🆕 Последние 20", callback_data="adm:users:recent")
    kb.button(text="✅ С активной подпиской", callback_data="adm:users:active")
    kb.button(text="« Назад", callback_data="adm:back")
    kb.adjust(1)
    return kb.as_markup()


def user_card(user_id: int, *, is_banned: bool, has_active: bool) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="➕ Продлить на N дней", callback_data=f"adm:u:ext:{user_id}")
    kb.button(text="🎁 Дать бонус-дни", callback_data=f"adm:u:bonus:{user_id}")
    if has_active:
        kb.button(text="🔒 Заморозить ключи", callback_data=f"adm:u:freeze:{user_id}")
        kb.button(text="🔓 Разморозить", callback_data=f"adm:u:unfreeze:{user_id}")
    if is_banned:
        kb.button(text="✅ Разбанить", callback_data=f"adm:u:unban:{user_id}")
    else:
        kb.button(text="⛔ Забанить", callback_data=f"adm:u:ban:{user_id}")
    kb.button(text="🔄 Обновить", callback_data=f"adm:u:view:{user_id}")
    kb.button(text="« Юзеры", callback_data="adm:users")
    kb.adjust(1, 2, 1, 1)
    return kb.as_markup()


def user_list_kb(users) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    for u in users:
        label = f"{u.first_name or '—'} · @{u.username or '—'} · {u.tg_id}"
        kb.button(text=label[:60], callback_data=f"adm:u:view:{u.id}")
    kb.button(text="« Юзеры", callback_data="adm:users")
    kb.adjust(1)
    return kb.as_markup()


def payments_menu() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="✅ Оплаченные (20)", callback_data="adm:p:paid")
    kb.button(text="⏳ Ожидающие", callback_data="adm:p:pending")
    kb.button(text="📊 По методам", callback_data="adm:p:bymethod")
    kb.button(text="« Назад", callback_data="adm:back")
    kb.adjust(1)
    return kb.as_markup()


def broadcast_audience() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="👥 Всем", callback_data="adm:bc:aud:all")
    kb.button(text="✅ Активные подписчики", callback_data="adm:bc:aud:active")
    kb.button(text="⛔ С истёкшей подпиской", callback_data="adm:bc:aud:expired")
    kb.button(text="🎁 Триал использован, не купил", callback_data="adm:bc:aud:trial_only")
    kb.button(text="« Отмена", callback_data="adm:bc:cancel")
    kb.adjust(1)
    return kb.as_markup()


def broadcast_confirm(total: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=f"🚀 Отправить ({total})", callback_data="adm:bc:send")
    kb.button(text="✏️ Переписать", callback_data="adm:bc:rewrite")
    kb.button(text="« Отмена", callback_data="adm:bc:cancel")
    kb.adjust(1)
    return kb.as_markup()


def server_kb() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="🔄 Обновить", callback_data="adm:srv")
    kb.button(text="📋 awg show (full)", callback_data="adm:srv:awgshow")
    kb.button(text="♻️ Перезапустить AmneziaWG", callback_data="adm:srv:restart")
    kb.button(text="« Назад", callback_data="adm:back")
    kb.adjust(1)
    return kb.as_markup()


def back_to_admin() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="« Назад", callback_data="adm:back")
    return kb.as_markup()


def cancel_fsm() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="« Отмена", callback_data="adm:bc:cancel")
    return kb.as_markup()
