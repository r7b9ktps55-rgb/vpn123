"""Админ-панель: /admin → полное inline-меню."""
from __future__ import annotations

import asyncio
import html
import logging
from datetime import datetime, timezone
from typing import Callable

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.config import TARIFFS, settings
from bot.database import repo
from bot.database.db import AsyncSessionLocal
from bot.database.models import Payment, Subscription, User
from bot.keyboards.admin import (
    admin_main,
    back_to_admin,
    broadcast_audience,
    broadcast_confirm,
    cancel_fsm,
    payments_menu,
    server_kb,
    user_card,
    user_list_kb,
    users_menu,
)
from bot.services.key_manager import disable_user_keys, enable_user_keys
from bot.services.server_stats import awg_show_raw, collect_stats, restart_amnezia
from bot.states.admin import BonusStates, BroadcastStates, ExtendStates, UserSearchStates
from bot.utils.texts import fmt_expires

logger = logging.getLogger(__name__)
router = Router(name="admin")


def is_admin(tg_id: int) -> bool:
    return tg_id in settings.admin_ids


# ===== Guard-middleware =====

async def _guard(event: Message | CallbackQuery) -> bool:
    """Возвращает True, если можно продолжать. Иначе отвечает и возвращает False."""
    if is_admin(event.from_user.id):
        return True
    if isinstance(event, CallbackQuery):
        await event.answer("Нет доступа", show_alert=True)
    return False


# ============ Вход ============

@router.message(Command("admin"))
async def admin_cmd(message: Message, state: FSMContext) -> None:
    if not await _guard(message):
        return
    await state.clear()
    await message.answer("🛠 <b>Админ-панель</b>\nВыбери раздел:", reply_markup=admin_main())


@router.callback_query(F.data == "adm:back")
async def back(cq: CallbackQuery, state: FSMContext) -> None:
    if not await _guard(cq):
        return
    await state.clear()
    await cq.message.edit_text("🛠 <b>Админ-панель</b>\nВыбери раздел:", reply_markup=admin_main())
    await cq.answer()


@router.callback_query(F.data == "adm:close")
async def close_panel(cq: CallbackQuery, state: FSMContext) -> None:
    if not await _guard(cq):
        return
    await state.clear()
    try:
        await cq.message.delete()
    except Exception:
        pass
    await cq.answer("Закрыто")


# ============ Дашборд ============

@router.callback_query(F.data == "adm:dash")
async def dashboard(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    await cq.answer("считаю…")
    async with AsyncSessionLocal() as session:
        counts = await repo.count_users_by_filter(session)
        rev = await repo.total_revenue(session)
    srv = await collect_stats()

    rev_lines = []
    for currency, cnt, total in rev:
        total = total or 0
        if currency == "XTR":
            rev_lines.append(f"  ⭐ Stars: <b>{total}</b> · {cnt} платежей")
        elif currency == "RUB":
            rev_lines.append(f"  ₽ RUB: <b>{total / 100:.0f}</b> · {cnt}")
        elif currency == "USDT":
            rev_lines.append(f"  🪙 USDT: <b>{total / 100:.2f}</b> · {cnt}")
        else:
            rev_lines.append(f"  {currency}: {total / 100:.2f} · {cnt}")
    if not rev_lines:
        rev_lines = ["  —"]

    text = (
        f"📊 <b>Дашборд</b>\n\n"
        f"<b>Юзеры</b>\n"
        f"  всего: <b>{counts['total']}</b>\n"
        f"  с активной подпиской: <b>{counts['with_active_sub']}</b>\n"
        f"  использовали триал: <b>{counts['trial_used']}</b>\n"
        f"  забанены: <b>{counts['banned']}</b>\n\n"
        f"<b>Ключи (активных)</b>: {counts['active_keys']}\n\n"
        f"<b>Выручка</b>\n" + "\n".join(rev_lines) + "\n\n"
        f"<b>Сервер</b>\n"
        f"  {srv.uptime}\n"
        f"  load: {srv.load}\n"
        f"  RAM: {srv.mem_used_mb}/{srv.mem_total_mb} МБ\n"
        f"  /: {srv.disk_used_gb}/{srv.disk_total_gb} ГБ ({srv.disk_used_pct}%)\n"
        f"  awg: <b>{srv.awg_status}</b> · пиров: {srv.awg_peers_active}/{srv.awg_peers_total}"
    )
    await cq.message.edit_text(text, reply_markup=back_to_admin())


# ============ Юзеры ============

@router.callback_query(F.data == "adm:users")
async def users_menu_cb(cq: CallbackQuery, state: FSMContext) -> None:
    if not await _guard(cq):
        return
    await state.clear()
    await cq.message.edit_text("👥 <b>Пользователи</b>\nВыбери действие:", reply_markup=users_menu())
    await cq.answer()


@router.callback_query(F.data == "adm:users:search")
async def users_search_start(cq: CallbackQuery, state: FSMContext) -> None:
    if not await _guard(cq):
        return
    await state.set_state(UserSearchStates.waiting_query)
    await cq.message.edit_text(
        "🔍 Введи <b>tg_id</b>, <b>@username</b> или часть имени:",
        reply_markup=back_to_admin(),
    )
    await cq.answer()


@router.message(UserSearchStates.waiting_query)
async def users_search_result(message: Message, state: FSMContext) -> None:
    if not is_admin(message.from_user.id):
        return
    query = (message.text or "").strip()
    await state.clear()
    async with AsyncSessionLocal() as session:
        users = await repo.search_users(session, query, limit=20)
    if not users:
        await message.answer("Ничего не нашёл 🤷", reply_markup=back_to_admin())
        return
    await message.answer(f"Нашёл {len(users)}:", reply_markup=user_list_kb(users))


@router.callback_query(F.data == "adm:users:recent")
async def users_recent(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    async with AsyncSessionLocal() as session:
        users = await repo.recent_users(session, 20)
    if not users:
        await cq.message.edit_text("Пользователей нет", reply_markup=back_to_admin())
    else:
        await cq.message.edit_text(f"🆕 Последние {len(users)}:", reply_markup=user_list_kb(users))
    await cq.answer()


@router.callback_query(F.data == "adm:users:active")
async def users_active(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    async with AsyncSessionLocal() as session:
        users = await repo.active_sub_users(session, 50)
    if not users:
        await cq.message.edit_text("Активных подписчиков нет", reply_markup=back_to_admin())
    else:
        await cq.message.edit_text(f"✅ С активной подпиской ({len(users)}):", reply_markup=user_list_kb(users))
    await cq.answer()


# --- карточка юзера ---

async def _render_user_card(session, user: User) -> tuple[str, object]:
    sub = await repo.get_active_subscription(session, user.id)
    keys = await repo.get_user_keys(session, user.id)
    paid_rows = await repo.get_user_paid_sum(session, user.id)
    paid_lines = []
    for currency, total in paid_rows:
        total = total or 0
        if currency == "XTR":
            paid_lines.append(f"⭐{total}")
        elif currency == "RUB":
            paid_lines.append(f"₽{total/100:.0f}")
        elif currency == "USDT":
            paid_lines.append(f"${total/100:.2f}")
        else:
            paid_lines.append(f"{currency}:{total}")
    paid_str = ", ".join(paid_lines) if paid_lines else "0"

    active_keys = sum(1 for k in keys if k.is_active)
    banned_mark = "⛔ забанен" if user.is_banned else "✅ ок"

    text = (
        f"👤 <b>{html.escape(user.first_name or '—')}</b>"
        + (f" · @{html.escape(user.username)}" if user.username else "")
        + f"\n<code>tg_id: {user.tg_id}</code>\n"
        f"<code>internal id: {user.id}</code>\n\n"
        f"📶 Статус: <b>{banned_mark}</b>\n"
        f"📅 Подписка: <b>{'до ' + fmt_expires(sub.expires_at) if sub else 'нет'}</b>\n"
        f"🔑 Ключи: {active_keys}/{len(keys)} активных\n"
        f"💰 Потратил: <b>{paid_str}</b>\n"
        f"🕐 Регистрация: {fmt_expires(user.created_at)}"
    )
    kb = user_card(user.id, is_banned=user.is_banned, has_active=bool(sub))
    return text, kb


@router.callback_query(F.data.startswith("adm:u:view:"))
async def user_view(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    user_id = int(cq.data.split(":")[-1])
    async with AsyncSessionLocal() as session:
        user = await repo.get_user_by_id(session, user_id)
        if not user:
            await cq.answer("Пользователь не найден", show_alert=True)
            return
        text, kb = await _render_user_card(session, user)
    try:
        await cq.message.edit_text(text, reply_markup=kb)
    except Exception:
        await cq.message.answer(text, reply_markup=kb)
    await cq.answer()


@router.callback_query(F.data.startswith("adm:u:ban:"))
async def user_ban(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    user_id = int(cq.data.split(":")[-1])
    async with AsyncSessionLocal() as session:
        await repo.set_user_banned(session, user_id, True)
        user = await repo.get_user_by_id(session, user_id)
        try:
            await disable_user_keys(session, user)
        except Exception:
            logger.exception("disable keys on ban")
        text, kb = await _render_user_card(session, user)
    await cq.message.edit_text(text, reply_markup=kb)
    await cq.answer("Забанен ⛔")


@router.callback_query(F.data.startswith("adm:u:unban:"))
async def user_unban(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    user_id = int(cq.data.split(":")[-1])
    async with AsyncSessionLocal() as session:
        await repo.set_user_banned(session, user_id, False)
        user = await repo.get_user_by_id(session, user_id)
        text, kb = await _render_user_card(session, user)
    await cq.message.edit_text(text, reply_markup=kb)
    await cq.answer("Разбанен ✅")


@router.callback_query(F.data.startswith("adm:u:freeze:"))
async def user_freeze(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    user_id = int(cq.data.split(":")[-1])
    async with AsyncSessionLocal() as session:
        user = await repo.get_user_by_id(session, user_id)
        if not user:
            await cq.answer("Нет", show_alert=True)
            return
        try:
            await disable_user_keys(session, user)
        except Exception:
            logger.exception("freeze")
        text, kb = await _render_user_card(session, user)
    await cq.message.edit_text(text, reply_markup=kb)
    await cq.answer("Заморожено 🔒")


@router.callback_query(F.data.startswith("adm:u:unfreeze:"))
async def user_unfreeze(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    user_id = int(cq.data.split(":")[-1])
    async with AsyncSessionLocal() as session:
        user = await repo.get_user_by_id(session, user_id)
        if not user:
            await cq.answer("Нет", show_alert=True)
            return
        try:
            await enable_user_keys(session, user)
        except Exception:
            logger.exception("unfreeze")
        text, kb = await _render_user_card(session, user)
    await cq.message.edit_text(text, reply_markup=kb)
    await cq.answer("Разморожено 🔓")


@router.callback_query(F.data.startswith("adm:u:ext:"))
async def user_extend_start(cq: CallbackQuery, state: FSMContext) -> None:
    if not await _guard(cq):
        return
    user_id = int(cq.data.split(":")[-1])
    await state.set_state(ExtendStates.waiting_days)
    await state.update_data(user_id=user_id, kind="extend")
    await cq.message.edit_text(
        f"➕ На сколько дней продлить подписку юзеру <code>{user_id}</code>?\nВведи число:",
        reply_markup=back_to_admin(),
    )
    await cq.answer()


@router.callback_query(F.data.startswith("adm:u:bonus:"))
async def user_bonus_start(cq: CallbackQuery, state: FSMContext) -> None:
    if not await _guard(cq):
        return
    user_id = int(cq.data.split(":")[-1])
    await state.set_state(BonusStates.waiting_days)
    await state.update_data(user_id=user_id, kind="bonus")
    await cq.message.edit_text(
        f"🎁 Сколько бонусных дней выдать юзеру <code>{user_id}</code>?",
        reply_markup=back_to_admin(),
    )
    await cq.answer()


@router.message(ExtendStates.waiting_days)
@router.message(BonusStates.waiting_days)
async def apply_days(message: Message, state: FSMContext, bot: Bot) -> None:
    if not is_admin(message.from_user.id):
        return
    data = await state.get_data()
    user_id = data.get("user_id")
    kind = data.get("kind", "extend")
    try:
        days = int((message.text or "").strip())
        if days <= 0 or days > 3650:
            raise ValueError
    except ValueError:
        await message.answer("Нужно целое число дней (1..3650). Попробуй снова или /admin")
        return

    await state.clear()
    async with AsyncSessionLocal() as session:
        user = await repo.get_user_by_id(session, user_id)
        if not user:
            await message.answer("Юзер не найден")
            return
        tariff = "bonus" if kind == "bonus" else "manual"
        sub = await repo.admin_extend(session, user, days, tariff_code=tariff)
        # включаем ключи (если были заморожены)
        try:
            await enable_user_keys(session, user)
        except Exception:
            logger.exception("enable on extend")
        text, kb = await _render_user_card(session, user)

    # уведомим юзера
    try:
        notify = (
            f"🎁 Тебе выдали бонусные <b>{days}</b> дней."
            if kind == "bonus"
            else f"✅ Подписка продлена на <b>{days}</b> дней."
        )
        notify += f"\nТеперь до: <b>{fmt_expires(sub.expires_at)}</b>"
        await bot.send_message(user.tg_id, notify)
    except Exception:
        logger.warning("не смог уведомить %s", user.tg_id)

    await message.answer(
        f"✅ Готово, +{days} дн. Подписка до <b>{fmt_expires(sub.expires_at)}</b>\n\n{text}",
        reply_markup=kb,
    )


# ============ Платежи ============

@router.callback_query(F.data == "adm:pays")
async def payments_root(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    await cq.message.edit_text("💰 <b>Платежи</b>\nВыбери вид:", reply_markup=payments_menu())
    await cq.answer()


async def _render_payments(session, payments: list[Payment]) -> str:
    if not payments:
        return "Пусто"
    lines = []
    for p in payments[:20]:
        curr = {"XTR": "⭐", "RUB": "₽", "USDT": "$"}.get(p.currency, p.currency)
        amt = p.amount if p.currency == "XTR" else p.amount / 100
        status_emoji = {"paid": "✅", "pending": "⏳", "failed": "❌", "expired": "⌛"}.get(p.status, "?")
        user = await repo.get_user_by_id(session, p.user_id)
        uname = f"@{user.username}" if user and user.username else (f"tg:{user.tg_id}" if user else "?")
        lines.append(
            f"{status_emoji} <b>{amt:.2f}</b> {curr} · {p.method} · {p.tariff_code} · {uname} · "
            f"<code>{p.created_at.strftime('%d.%m %H:%M')}</code>"
        )
    return "\n".join(lines)


@router.callback_query(F.data == "adm:p:paid")
async def pays_paid(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    async with AsyncSessionLocal() as session:
        pays = await repo.list_payments(session, status="paid", limit=20)
        text = await _render_payments(session, pays)
    await cq.message.edit_text(f"✅ <b>Оплаченные</b>\n\n{text}", reply_markup=back_to_admin())
    await cq.answer()


@router.callback_query(F.data == "adm:p:pending")
async def pays_pending(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    async with AsyncSessionLocal() as session:
        pays = await repo.list_payments(session, status="pending", limit=20)
        text = await _render_payments(session, pays)
    await cq.message.edit_text(f"⏳ <b>Ожидающие</b>\n\n{text}", reply_markup=back_to_admin())
    await cq.answer()


@router.callback_query(F.data == "adm:p:bymethod")
async def pays_by_method(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    async with AsyncSessionLocal() as session:
        rows = await repo.payments_by_method(session)
    if not rows:
        await cq.message.edit_text("Платежей нет", reply_markup=back_to_admin())
        await cq.answer()
        return
    lines = []
    emoji = {"stars": "⭐", "crypto": "🪙", "yookassa": "💳"}
    for method, cnt, total in rows:
        total = total or 0
        e = emoji.get(method, "•")
        lines.append(f"{e} <b>{method}</b>: {cnt} платежей, сумма {total}")
    await cq.message.edit_text("📊 <b>По методам</b>\n\n" + "\n".join(lines), reply_markup=back_to_admin())
    await cq.answer()


# ============ Рассылка ============

@router.callback_query(F.data == "adm:bcast")
async def broadcast_start(cq: CallbackQuery, state: FSMContext) -> None:
    if not await _guard(cq):
        return
    await state.set_state(BroadcastStates.waiting_audience)
    await cq.message.edit_text("📢 <b>Рассылка</b>\n\nКому отправляем?", reply_markup=broadcast_audience())
    await cq.answer()


@router.callback_query(F.data == "adm:bc:cancel")
async def broadcast_cancel(cq: CallbackQuery, state: FSMContext) -> None:
    if not await _guard(cq):
        return
    await state.clear()
    await cq.message.edit_text("Рассылка отменена.", reply_markup=back_to_admin())
    await cq.answer()


@router.callback_query(F.data.startswith("adm:bc:aud:"))
async def broadcast_audience_pick(cq: CallbackQuery, state: FSMContext) -> None:
    if not await _guard(cq):
        return
    kind = cq.data.split(":")[-1]
    async with AsyncSessionLocal() as session:
        ids = await repo.audience_ids(session, kind)
    await state.update_data(audience=kind, ids=ids)
    await state.set_state(BroadcastStates.waiting_text)
    label = {
        "all": "всем (не забаненным)",
        "active": "активным подписчикам",
        "expired": "с истёкшей подпиской",
        "trial_only": "использовали триал, но не купили",
    }.get(kind, kind)
    await cq.message.edit_text(
        f"🎯 Аудитория: <b>{label}</b> · <b>{len(ids)}</b> получателей\n\n"
        "Отправь текст сообщения (HTML можно, эмодзи — да):",
        reply_markup=cancel_fsm(),
    )
    await cq.answer()


@router.message(BroadcastStates.waiting_text)
async def broadcast_text(message: Message, state: FSMContext) -> None:
    if not is_admin(message.from_user.id):
        return
    data = await state.get_data()
    await state.update_data(text=message.html_text)
    await state.set_state(BroadcastStates.waiting_confirm)
    ids = data.get("ids", [])
    await message.answer(
        f"📝 <b>Превью:</b>\n\n{message.html_text}\n\n"
        f"⬆️ Будет отправлено <b>{len(ids)}</b> получателям. Подтверди:",
        reply_markup=broadcast_confirm(len(ids)),
    )


@router.callback_query(F.data == "adm:bc:rewrite")
async def broadcast_rewrite(cq: CallbackQuery, state: FSMContext) -> None:
    if not await _guard(cq):
        return
    await state.set_state(BroadcastStates.waiting_text)
    await cq.message.edit_text("Отправь новый текст:", reply_markup=cancel_fsm())
    await cq.answer()


@router.callback_query(F.data == "adm:bc:send")
async def broadcast_send(cq: CallbackQuery, state: FSMContext, bot: Bot) -> None:
    if not await _guard(cq):
        return
    data = await state.get_data()
    ids: list[int] = data.get("ids", [])
    text: str = data.get("text", "")
    await state.clear()
    if not ids or not text:
        await cq.answer("Нечего слать", show_alert=True)
        return

    await cq.message.edit_text(
        f"🚀 Отправляю <b>{len(ids)}</b>… статус будет обновляться ниже.",
        reply_markup=None,
    )
    status_msg = await cq.message.answer("0/0 отправлено…")

    sent, failed = 0, 0
    for i, tg_id in enumerate(ids, start=1):
        try:
            await bot.send_message(tg_id, text)
            sent += 1
        except Exception:
            failed += 1
        if i % 25 == 0 or i == len(ids):
            try:
                await status_msg.edit_text(f"Прогресс: <b>{i}/{len(ids)}</b> · ✅ {sent} · ❌ {failed}")
            except Exception:
                pass
        await asyncio.sleep(0.05)  # укладываемся в 30 msg/sec

    await status_msg.edit_text(
        f"✅ Готово: доставлено <b>{sent}</b>, ошибок <b>{failed}</b>",
        reply_markup=back_to_admin(),
    )
    await cq.answer("Отправлено")


# ============ Сервер ============

@router.callback_query(F.data == "adm:srv")
async def server_view(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    await cq.answer("собираю данные…")
    srv = await collect_stats()
    if srv.error:
        text = f"❌ Ошибка: <code>{html.escape(srv.error)}</code>"
    else:
        text = (
            f"🛠 <b>Сервер</b>\n\n"
            f"{srv.uptime}\n"
            f"load: <code>{srv.load}</code>\n\n"
            f"RAM: <b>{srv.mem_used_mb}</b>/{srv.mem_total_mb} МБ\n"
            f"Disk /: <b>{srv.disk_used_gb}</b>/{srv.disk_total_gb} ГБ (<b>{srv.disk_used_pct}%</b>)\n\n"
            f"AmneziaWG: <b>{srv.awg_status}</b>\n"
            f"Пиров всего: <b>{srv.awg_peers_total}</b>\n"
            f"Активных (handshake &lt; 3 мин): <b>{srv.awg_peers_active}</b>"
        )
    await cq.message.edit_text(text, reply_markup=server_kb())


@router.callback_query(F.data == "adm:srv:awgshow")
async def srv_awgshow(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    raw = await awg_show_raw()
    snippet = html.escape(raw[:3800]) if raw else "—"
    await cq.message.edit_text(
        f"<pre>{snippet}</pre>",
        reply_markup=server_kb(),
    )
    await cq.answer()


@router.callback_query(F.data == "adm:srv:restart")
async def srv_restart(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    await cq.answer("перезапускаю…")
    ok, msg = await restart_amnezia()
    await cq.message.edit_text(
        ("✅ " if ok else "❌ ") + html.escape(msg),
        reply_markup=server_kb(),
    )


# ============ Тарифы ============

@router.callback_query(F.data == "adm:tariffs")
async def tariffs_view(cq: CallbackQuery) -> None:
    if not await _guard(cq):
        return
    lines = [f"⚙️ <b>Тарифы</b> (редактируй в <code>bot/config.py</code>, перезапусти бота)\n"]
    for t in TARIFFS.values():
        lines.append(
            f"<b>{t.label}</b> ({t.days} дн): "
            f"₽{t.price_rub} · ⭐{t.price_stars} · ${t.price_usd:.2f}"
        )
    lines.append(f"\n🎁 Триал: <b>{settings.TRIAL_DAYS}</b> дней")
    await cq.message.edit_text("\n".join(lines), reply_markup=back_to_admin())
    await cq.answer()


# ============ Старые быстрые команды (для совместимости) ============

@router.message(Command("stats"))
async def quick_stats(message: Message) -> None:
    if not is_admin(message.from_user.id):
        return
    async with AsyncSessionLocal() as session:
        counts = await repo.count_users_by_filter(session)
    await message.answer(
        f"👥 {counts['total']} юзеров · ✅ {counts['with_active_sub']} активных · "
        f"🔑 {counts['active_keys']} ключей\n/admin — полная панель"
    )


@router.message(Command("ping"))
async def quick_ping(message: Message) -> None:
    if not is_admin(message.from_user.id):
        return
    from bot.services.amnezia import get_service
    async with AsyncSessionLocal() as session:
        srv = await repo.get_default_server(session)
    if not srv:
        await message.answer("❌ Нет настроенных VPN-серверов")
        return
    try:
        svc = get_service(srv)
        rc, out, _ = await svc.ssh.run("uptime", check=False)
        await message.answer(
            f"✅ SSH ok ({srv.host})\n<pre>{html.escape(out.strip())}</pre>"
        )
    except Exception as e:
        await message.answer(f"❌ SSH fail: <code>{html.escape(str(e))}</code>")
