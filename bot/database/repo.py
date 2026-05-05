"""Репозиторий: все запросы к БД собраны здесь."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Iterable

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.models import (
    Payment,
    PaymentStatus,
    PromoCode,
    PromoRedemption,
    ReferralReward,
    Server,
    Subscription,
    User,
    VpnKey,
)


# ---------- users ----------

async def get_or_create_user(
    session: AsyncSession,
    tg_id: int,
    *,
    username: str | None = None,
    first_name: str | None = None,
    language_code: str | None = None,
    referrer_tg_id: int | None = None,
) -> tuple[User, bool]:
    """Возвращает (user, created)."""
    user = (await session.execute(select(User).where(User.tg_id == tg_id))).scalar_one_or_none()
    if user:
        # обновим имя/username если изменились
        changed = False
        if username != user.username:
            user.username = username
            changed = True
        if first_name != user.first_name:
            user.first_name = first_name
            changed = True
        if changed:
            await session.commit()
        return user, False

    referrer = None
    if referrer_tg_id and referrer_tg_id != tg_id:
        referrer = (
            await session.execute(select(User).where(User.tg_id == referrer_tg_id))
        ).scalar_one_or_none()

    user = User(
        tg_id=tg_id,
        username=username,
        first_name=first_name,
        language_code=language_code,
        referrer_id=referrer.id if referrer else None,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user, True


async def count_users(session: AsyncSession) -> int:
    return (await session.execute(select(func.count()).select_from(User))).scalar_one()


# ---------- subscriptions ----------

async def get_active_subscription(session: AsyncSession, user_id: int) -> Subscription | None:
    now = datetime.now(tz=timezone.utc)
    q = (
        select(Subscription)
        .where(Subscription.user_id == user_id, Subscription.is_active.is_(True), Subscription.expires_at > now)
        .order_by(Subscription.expires_at.desc())
        .limit(1)
    )
    return (await session.execute(q)).scalar_one_or_none()


async def grant_trial(session: AsyncSession, user: User, days: int) -> Subscription:
    now = datetime.now(tz=timezone.utc)
    sub = Subscription(
        user_id=user.id,
        tariff_code="trial",
        starts_at=now,
        expires_at=now + timedelta(days=days),
        is_active=True,
    )
    user.trial_used = True
    session.add(sub)
    await session.commit()
    await session.refresh(sub)
    return sub


async def extend_subscription(session: AsyncSession, user: User, tariff_code: str, days: int) -> Subscription:
    """Продлевает активную подписку или создаёт новую."""
    active = await get_active_subscription(session, user.id)
    now = datetime.now(tz=timezone.utc)

    if active:
        active.expires_at = active.expires_at + timedelta(days=days)
        active.tariff_code = tariff_code
        active.reminder_3d_sent = False
        active.reminder_1d_sent = False
        await session.commit()
        await session.refresh(active)
        return active

    sub = Subscription(
        user_id=user.id,
        tariff_code=tariff_code,
        starts_at=now,
        expires_at=now + timedelta(days=days),
        is_active=True,
    )
    session.add(sub)
    await session.commit()
    await session.refresh(sub)
    return sub


async def deactivate_expired(session: AsyncSession) -> list[Subscription]:
    """Находит и помечает истёкшие подписки. Возвращает список того, что дезактивировали."""
    now = datetime.now(tz=timezone.utc)
    q = select(Subscription).where(Subscription.is_active.is_(True), Subscription.expires_at <= now)
    expired = (await session.execute(q)).scalars().all()
    for s in expired:
        s.is_active = False
    await session.commit()
    return list(expired)


async def subscriptions_needing_reminder(
    session: AsyncSession, *, days_left: int
) -> list[Subscription]:
    """Подписки, у которых до истечения осталось ~days_left дней и напоминание ещё не слали."""
    now = datetime.now(tz=timezone.utc)
    lo = now + timedelta(days=days_left - 1)
    hi = now + timedelta(days=days_left)
    flag = Subscription.reminder_1d_sent if days_left <= 1 else Subscription.reminder_3d_sent
    q = select(Subscription).where(
        Subscription.is_active.is_(True),
        Subscription.expires_at > lo,
        Subscription.expires_at <= hi,
        flag.is_(False),
    )
    return list((await session.execute(q)).scalars().all())


async def count_active_subs(session: AsyncSession) -> int:
    now = datetime.now(tz=timezone.utc)
    q = select(func.count()).select_from(Subscription).where(
        Subscription.is_active.is_(True), Subscription.expires_at > now
    )
    return (await session.execute(q)).scalar_one()


# ---------- keys ----------

async def get_user_keys(session: AsyncSession, user_id: int) -> list[VpnKey]:
    q = select(VpnKey).where(VpnKey.user_id == user_id).order_by(VpnKey.created_at)
    return list((await session.execute(q)).scalars().all())


async def add_key(session: AsyncSession, **kwargs) -> VpnKey:
    key = VpnKey(**kwargs)
    session.add(key)
    await session.commit()
    await session.refresh(key)
    return key


async def set_keys_active(session: AsyncSession, user_id: int, active: bool) -> None:
    await session.execute(update(VpnKey).where(VpnKey.user_id == user_id).values(is_active=active))
    await session.commit()


async def get_used_addresses(session: AsyncSession) -> set[str]:
    rows = (await session.execute(select(VpnKey.address))).scalars().all()
    return set(rows)


# ---------- payments ----------

async def create_payment(
    session: AsyncSession,
    *,
    user_id: int,
    tariff_code: str,
    method: str,
    amount: int,
    currency: str,
    external_id: str | None = None,
) -> Payment:
    p = Payment(
        user_id=user_id,
        tariff_code=tariff_code,
        method=method,
        amount=amount,
        currency=currency,
        external_id=external_id,
    )
    session.add(p)
    await session.commit()
    await session.refresh(p)
    return p


async def mark_payment_paid(session: AsyncSession, payment: Payment) -> None:
    payment.status = PaymentStatus.PAID.value
    payment.paid_at = datetime.now(tz=timezone.utc)
    await session.commit()


async def get_payment_by_external(session: AsyncSession, external_id: str) -> Payment | None:
    q = select(Payment).where(Payment.external_id == external_id).limit(1)
    return (await session.execute(q)).scalar_one_or_none()


async def total_revenue(session: AsyncSession) -> list[tuple[str, int, int]]:
    """Возвращает (currency, count, sum_amount) по статусу PAID."""
    q = (
        select(Payment.currency, func.count(), func.sum(Payment.amount))
        .where(Payment.status == PaymentStatus.PAID.value)
        .group_by(Payment.currency)
    )
    return list((await session.execute(q)).all())


# ---------- admin: users ----------

async def search_users(session: AsyncSession, query: str, *, limit: int = 20) -> list[User]:
    """Поиск по id (если число), username или first_name (ILIKE)."""
    query = query.strip().lstrip("@")
    q = select(User)
    if query.isdigit():
        q = q.where((User.tg_id == int(query)) | (User.id == int(query)))
    else:
        like = f"%{query}%"
        q = q.where((User.username.ilike(like)) | (User.first_name.ilike(like)))
    q = q.order_by(User.created_at.desc()).limit(limit)
    return list((await session.execute(q)).scalars().all())


async def recent_users(session: AsyncSession, limit: int = 20) -> list[User]:
    q = select(User).order_by(User.created_at.desc()).limit(limit)
    return list((await session.execute(q)).scalars().all())


async def active_sub_users(session: AsyncSession, limit: int = 50) -> list[User]:
    now = datetime.now(tz=timezone.utc)
    q = (
        select(User)
        .join(Subscription, Subscription.user_id == User.id)
        .where(Subscription.is_active.is_(True), Subscription.expires_at > now)
        .order_by(Subscription.expires_at.desc())
        .limit(limit)
    )
    return list((await session.execute(q)).scalars().unique().all())


async def get_user_by_id(session: AsyncSession, user_id: int) -> User | None:
    return (await session.execute(select(User).where(User.id == user_id))).scalar_one_or_none()


async def get_user_paid_sum(session: AsyncSession, user_id: int) -> list[tuple[str, int]]:
    q = (
        select(Payment.currency, func.sum(Payment.amount))
        .where(Payment.user_id == user_id, Payment.status == PaymentStatus.PAID.value)
        .group_by(Payment.currency)
    )
    return list((await session.execute(q)).all())


async def set_user_banned(session: AsyncSession, user_id: int, banned: bool) -> None:
    await session.execute(update(User).where(User.id == user_id).values(is_banned=banned))
    await session.commit()


async def admin_extend(session: AsyncSession, user: User, days: int, tariff_code: str = "manual") -> Subscription:
    """Ручное продление подписки админом. Создаёт её, если не было."""
    return await extend_subscription(session, user, tariff_code, days)


# ---------- admin: dashboards ----------

async def count_users_by_filter(session: AsyncSession) -> dict[str, int]:
    now = datetime.now(tz=timezone.utc)
    total = (await session.execute(select(func.count()).select_from(User))).scalar_one()
    banned = (await session.execute(select(func.count()).select_from(User).where(User.is_banned.is_(True)))).scalar_one()
    trial_used = (await session.execute(select(func.count()).select_from(User).where(User.trial_used.is_(True)))).scalar_one()
    with_active = (
        await session.execute(
            select(func.count(func.distinct(Subscription.user_id)))
            .where(Subscription.is_active.is_(True), Subscription.expires_at > now)
        )
    ).scalar_one()
    active_keys = (
        await session.execute(select(func.count()).select_from(VpnKey).where(VpnKey.is_active.is_(True)))
    ).scalar_one()
    return {
        "total": total,
        "banned": banned,
        "trial_used": trial_used,
        "with_active_sub": with_active,
        "active_keys": active_keys,
    }


# ---------- admin: payments ----------

async def list_payments(
    session: AsyncSession, *, status: str | None = None, limit: int = 20
) -> list[Payment]:
    q = select(Payment)
    if status:
        q = q.where(Payment.status == status)
    q = q.order_by(Payment.created_at.desc()).limit(limit)
    return list((await session.execute(q)).scalars().all())


async def payments_by_method(session: AsyncSession) -> list[tuple[str, int, int]]:
    q = (
        select(Payment.method, func.count(), func.sum(Payment.amount))
        .where(Payment.status == PaymentStatus.PAID.value)
        .group_by(Payment.method)
    )
    return list((await session.execute(q)).all())


# ---------- admin: broadcast audiences ----------

# ---------- promo codes ----------

async def get_active_promo_by_code(session: AsyncSession, code: str) -> PromoCode | None:
    """Найти активный непросроченный промокод по строке (без учёта регистра)."""
    code = (code or "").strip().upper()
    if not code:
        return None
    now = datetime.now(tz=timezone.utc)
    q = select(PromoCode).where(
        func.upper(PromoCode.code) == code,
        PromoCode.is_active.is_(True),
    ).limit(1)
    promo = (await session.execute(q)).scalar_one_or_none()
    if not promo:
        return None
    # просрочен?
    if promo.expires_at:
        exp = promo.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < now:
            return None
    # лимит исчерпан?
    if promo.max_uses is not None and promo.used_count >= promo.max_uses:
        return None
    return promo


async def count_user_redemptions(session: AsyncSession, promo_id: int, user_id: int) -> int:
    q = (
        select(func.count())
        .select_from(PromoRedemption)
        .where(
            PromoRedemption.promo_id == promo_id,
            PromoRedemption.user_id == user_id,
        )
    )
    return (await session.execute(q)).scalar_one()


async def promo_applies_to_tariff(promo: PromoCode, tariff_code: str) -> bool:
    if not promo.applies_to:
        return True
    allowed = {x.strip() for x in promo.applies_to.split(",") if x.strip()}
    return tariff_code in allowed


async def record_promo_redemption(
    session: AsyncSession,
    *,
    promo: PromoCode,
    user_id: int,
    payment_id: int | None,
    discount_amount: int | None,
    bonus_days: int | None,
    tariff_code: str | None,
) -> PromoRedemption:
    promo.used_count = (promo.used_count or 0) + 1
    r = PromoRedemption(
        promo_id=promo.id,
        user_id=user_id,
        payment_id=payment_id,
        discount_amount=discount_amount,
        bonus_days=bonus_days,
        tariff_code=tariff_code,
    )
    session.add(r)
    await session.commit()
    await session.refresh(r)
    return r


async def list_promos(session: AsyncSession, *, only_active: bool = False) -> list[PromoCode]:
    q = select(PromoCode)
    if only_active:
        q = q.where(PromoCode.is_active.is_(True))
    q = q.order_by(PromoCode.created_at.desc())
    return list((await session.execute(q)).scalars().all())


async def get_promo_by_id(session: AsyncSession, promo_id: int) -> PromoCode | None:
    return (await session.execute(select(PromoCode).where(PromoCode.id == promo_id))).scalar_one_or_none()


async def create_promo(session: AsyncSession, **fields) -> PromoCode:
    fields["code"] = fields.get("code", "").strip().upper()
    p = PromoCode(**fields)
    session.add(p)
    await session.commit()
    await session.refresh(p)
    return p


async def list_redemptions_for_promo(
    session: AsyncSession, promo_id: int, *, limit: int = 100
) -> list[PromoRedemption]:
    q = (
        select(PromoRedemption)
        .where(PromoRedemption.promo_id == promo_id)
        .order_by(PromoRedemption.redeemed_at.desc())
        .limit(limit)
    )
    return list((await session.execute(q)).scalars().all())


# ---------- servers ----------

async def list_servers(session: AsyncSession, *, only_active: bool = False) -> list[Server]:
    q = select(Server)
    if only_active:
        q = q.where(Server.is_active.is_(True))
    q = q.order_by(Server.id)
    return list((await session.execute(q)).scalars().all())


async def list_visible_servers(session: AsyncSession) -> list[Server]:
    """Серверы, видимые юзеру для выбора локации (active + visible)."""
    q = select(Server).where(
        Server.is_active.is_(True), Server.is_visible.is_(True)
    ).order_by(Server.id)
    return list((await session.execute(q)).scalars().all())


async def get_server(session: AsyncSession, server_id: int) -> Server | None:
    return (
        await session.execute(select(Server).where(Server.id == server_id))
    ).scalar_one_or_none()


async def get_default_server(session: AsyncSession) -> Server | None:
    """Сервер по умолчанию (помечен is_default). Если такого нет — берёт первый активный."""
    q = select(Server).where(
        Server.is_default.is_(True), Server.is_active.is_(True)
    ).limit(1)
    s = (await session.execute(q)).scalar_one_or_none()
    if s:
        return s
    q = select(Server).where(Server.is_active.is_(True)).order_by(Server.id).limit(1)
    return (await session.execute(q)).scalar_one_or_none()


async def count_keys_per_server(session: AsyncSession) -> dict[int, int]:
    """Возвращает {server_id: count_active_keys} для всех серверов."""
    q = (
        select(VpnKey.server_id, func.count())
        .where(VpnKey.is_active.is_(True))
        .group_by(VpnKey.server_id)
    )
    rows = (await session.execute(q)).all()
    return {sid: cnt for sid, cnt in rows if sid is not None}


async def pick_server_for_new_key(session: AsyncSession) -> Server | None:
    """Выбирает сервер с наименьшим количеством активных ключей среди active.
    Игнорирует серверы где достигнут max_keys."""
    servers = await list_servers(session, only_active=True)
    if not servers:
        return None
    counts = await count_keys_per_server(session)
    candidates = []
    for s in servers:
        c = counts.get(s.id, 0)
        if s.max_keys is not None and c >= s.max_keys:
            continue
        candidates.append((c, s.id, s))
    if not candidates:
        return None
    candidates.sort(key=lambda x: (x[0], x[1]))  # min keys, потом min id
    return candidates[0][2]


async def create_server(session: AsyncSession, **fields) -> Server:
    s = Server(**fields)
    session.add(s)
    await session.commit()
    await session.refresh(s)
    return s


async def delete_server(session: AsyncSession, server_id: int) -> bool:
    """Удаляет сервер. Возвращает False если есть привязанные ключи."""
    keys_count = (
        await session.execute(
            select(func.count())
            .select_from(VpnKey)
            .where(VpnKey.server_id == server_id)
        )
    ).scalar_one()
    if keys_count:
        return False
    srv = await get_server(session, server_id)
    if not srv:
        return False
    await session.delete(srv)
    await session.commit()
    return True


async def set_default_server(session: AsyncSession, server_id: int) -> bool:
    """Делает сервер default (сбрасывает флаг у других)."""
    srv = await get_server(session, server_id)
    if not srv:
        return False
    await session.execute(update(Server).values(is_default=False))
    srv.is_default = True
    await session.commit()
    return True


async def get_unique_servers_for_user_keys(
    session: AsyncSession, user_id: int
) -> list[Server]:
    """Возвращает уникальный список серверов, где у юзера есть ключи."""
    q = (
        select(Server)
        .join(VpnKey, VpnKey.server_id == Server.id)
        .where(VpnKey.user_id == user_id)
        .group_by(Server.id)
    )
    return list((await session.execute(q)).scalars().all())


async def get_used_addresses_for_server(
    session: AsyncSession, server_id: int
) -> set[str]:
    """Уже занятые адреса в подсети этого сервера."""
    q = select(VpnKey.address).where(VpnKey.server_id == server_id)
    rows = (await session.execute(q)).scalars().all()
    return set(rows)


# ---------- referrals ----------

async def get_referrer(session: AsyncSession, user: User) -> User | None:
    if not user.referrer_id:
        return None
    return (
        await session.execute(select(User).where(User.id == user.referrer_id))
    ).scalar_one_or_none()


async def count_referrals(session: AsyncSession, user_id: int) -> int:
    """Сколько юзеров пришли по моей ссылке."""
    return (
        await session.execute(
            select(func.count()).select_from(User).where(User.referrer_id == user_id)
        )
    ).scalar_one()


async def count_paid_referrals(session: AsyncSession, user_id: int) -> int:
    """Сколько из приглашённых реально оплатили (т.е. за них уже начислен бонус)."""
    return (
        await session.execute(
            select(func.count())
            .select_from(ReferralReward)
            .where(ReferralReward.referrer_id == user_id)
        )
    ).scalar_one()


async def total_referral_days_earned(session: AsyncSession, user_id: int) -> int:
    """Сколько всего бонусных дней получил юзер как реферер."""
    res = (
        await session.execute(
            select(func.coalesce(func.sum(ReferralReward.days_to_referrer), 0))
            .where(ReferralReward.referrer_id == user_id)
        )
    ).scalar_one()
    return int(res or 0)


async def apply_referral_reward(
    session: AsyncSession,
    referred_user: User,
    payment: Payment | None,
    days: int,
) -> tuple[User | None, ReferralReward | None]:
    """
    Если у пользователя есть referrer и бонус ещё не начислялся — начисляет
    обоим (рефереру и приглашённому) дополнительные дни.
    Возвращает (referrer, ReferralReward) или (None, None) если ничего не начислили.
    """
    if days <= 0:
        return None, None
    if not referred_user.referrer_id:
        return None, None
    if referred_user.referral_reward_granted:
        return None, None

    referrer = (
        await session.execute(select(User).where(User.id == referred_user.referrer_id))
    ).scalar_one_or_none()
    if not referrer or referrer.is_banned:
        return None, None

    # продлеваем подписку у обоих
    await extend_subscription(session, referrer, "referral_bonus", days)
    await extend_subscription(session, referred_user, "referral_bonus", days)

    referred_user.referral_reward_granted = True
    reward = ReferralReward(
        referrer_id=referrer.id,
        referred_id=referred_user.id,
        payment_id=payment.id if payment else None,
        days_to_referrer=days,
        days_to_referred=days,
    )
    session.add(reward)
    await session.commit()
    await session.refresh(reward)
    return referrer, reward


async def list_top_referrers(
    session: AsyncSession, limit: int = 20
) -> list[tuple[User, int, int]]:
    """Топ рефереров: (user, paid_referrals_count, total_days_earned)."""
    q = (
        select(
            User,
            func.count(ReferralReward.id).label("paid_count"),
            func.coalesce(func.sum(ReferralReward.days_to_referrer), 0).label("days"),
        )
        .join(ReferralReward, ReferralReward.referrer_id == User.id)
        .group_by(User.id)
        .order_by(func.sum(ReferralReward.days_to_referrer).desc())
        .limit(limit)
    )
    return [(row[0], int(row[1]), int(row[2])) for row in (await session.execute(q)).all()]


async def list_referrals_for_user(
    session: AsyncSession, user_id: int, *, limit: int = 200
) -> list[User]:
    q = (
        select(User)
        .where(User.referrer_id == user_id)
        .order_by(desc(User.created_at))
        .limit(limit)
    )
    return list((await session.execute(q)).scalars().all())


async def list_recent_rewards(session: AsyncSession, limit: int = 50) -> list[ReferralReward]:
    q = (
        select(ReferralReward)
        .order_by(desc(ReferralReward.granted_at))
        .limit(limit)
    )
    return list((await session.execute(q)).scalars().all())


# ---------- admin: broadcast audiences ----------

async def audience_ids(session: AsyncSession, kind: str) -> list[int]:
    """Возвращает список tg_id по типу аудитории."""
    now = datetime.now(tz=timezone.utc)
    q = select(User.tg_id).where(User.is_banned.is_(False))

    if kind == "all":
        pass
    elif kind == "active":
        q = (
            select(User.tg_id)
            .join(Subscription, Subscription.user_id == User.id)
            .where(
                User.is_banned.is_(False),
                Subscription.is_active.is_(True),
                Subscription.expires_at > now,
            )
            .distinct()
        )
    elif kind == "expired":
        # были подписки, сейчас ни одной активной
        sub_active = (
            select(Subscription.user_id)
            .where(Subscription.is_active.is_(True), Subscription.expires_at > now)
            .subquery()
        )
        sub_any = select(Subscription.user_id).subquery()
        q = (
            select(User.tg_id)
            .where(
                User.is_banned.is_(False),
                User.id.in_(select(sub_any.c.user_id)),
                ~User.id.in_(select(sub_active.c.user_id)),
            )
        )
    elif kind == "trial_only":
        # триал использован, но ни одного PAID платежа
        paid_users = select(Payment.user_id).where(Payment.status == PaymentStatus.PAID.value).subquery()
        q = select(User.tg_id).where(
            User.is_banned.is_(False),
            User.trial_used.is_(True),
            ~User.id.in_(select(paid_users.c.user_id)),
        )
    return [row[0] for row in (await session.execute(q)).all()]
