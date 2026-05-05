"""SQLAlchemy ORM модели."""
from __future__ import annotations

from datetime import datetime
from enum import Enum

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class PaymentStatus(str, Enum):
    PENDING = "pending"
    PAID = "paid"
    FAILED = "failed"
    EXPIRED = "expired"


class PaymentMethod(str, Enum):
    STARS = "stars"
    CRYPTO = "crypto"
    YOOKASSA = "yookassa"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tg_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    first_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    language_code: Mapped[str | None] = mapped_column(String(8), nullable=True)
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False)
    trial_used: Mapped[bool] = mapped_column(Boolean, default=False)
    referrer_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("users.id"), nullable=True)
    # Бонус за приглашение этого юзера уже начислен (защита от двойного начисления).
    referral_reward_granted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    subscriptions: Mapped[list["Subscription"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    keys: Mapped[list["VpnKey"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    payments: Mapped[list["Payment"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class Subscription(Base):
    __tablename__ = "subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    tariff_code: Mapped[str] = mapped_column(String(16))  # 'trial' / '1m' / '3m' / '6m' / '12m'
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    reminder_3d_sent: Mapped[bool] = mapped_column(Boolean, default=False)
    reminder_1d_sent: Mapped[bool] = mapped_column(Boolean, default=False)

    user: Mapped["User"] = relationship(back_populates="subscriptions")


class Server(Base):
    """VPN-сервер с AmneziaWG. Поддерживает несколько серверов для балансировки нагрузки
    и/или выбора локации пользователем."""
    __tablename__ = "servers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64))  # human-readable, например "🇳🇱 Нидерланды"
    host: Mapped[str] = mapped_column(String(128))  # IP или hostname

    ssh_port: Mapped[int] = mapped_column(Integer, default=22)
    ssh_user: Mapped[str] = mapped_column(String(64), default="root")
    # ssh_auth: "key" или "password". Один из двух полей ниже должен быть заполнен.
    ssh_auth: Mapped[str] = mapped_column(String(16), default="key")
    ssh_key_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    ssh_password: Mapped[str | None] = mapped_column(String(255), nullable=True)

    awg_config_path: Mapped[str] = mapped_column(
        String(255), default="/etc/amnezia/amneziawg/awg0.conf"
    )
    awg_interface: Mapped[str] = mapped_column(String(32), default="awg0")
    awg_endpoint: Mapped[str] = mapped_column(String(128))  # "1.2.3.4:51820"
    awg_client_dns: Mapped[str] = mapped_column(String(64), default="1.1.1.1, 1.0.0.1")
    awg_subnet: Mapped[str] = mapped_column(String(32), default="10.8.0.0/24")

    # включён ли сервер в работу (новые ключи будут на нём выдаваться)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    # показывать ли юзеру в меню выбора локации (если False — сервер участвует только
    # в авто-балансировке, юзеру не виден)
    is_visible: Mapped[bool] = mapped_column(Boolean, default=True)
    # сервер по умолчанию (используется как fallback и для миграции старых ключей)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    # лимит ключей на сервер; None = без лимита
    max_keys: Mapped[int | None] = mapped_column(Integer, nullable=True)

    notes: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    keys: Mapped[list["VpnKey"]] = relationship(back_populates="server")


class VpnKey(Base):
    """Пир в AmneziaWG, привязанный к пользователю и серверу."""
    __tablename__ = "vpn_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # server_id может быть NULL у легаси-ключей до миграции; миграция проставит его в default
    server_id: Mapped[int | None] = mapped_column(
        ForeignKey("servers.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    name: Mapped[str] = mapped_column(String(64))  # имя пира (для удобства)
    public_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    private_key: Mapped[str] = mapped_column(String(64))  # храним, чтобы перевыдавать клиенту
    preshared_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    address: Mapped[str] = mapped_column(String(32))  # IP в сети AmneziaWG, например 10.8.0.5
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    user: Mapped["User"] = relationship(back_populates="keys")
    server: Mapped["Server | None"] = relationship(back_populates="keys")


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    tariff_code: Mapped[str] = mapped_column(String(16))
    method: Mapped[str] = mapped_column(String(16))  # PaymentMethod
    amount: Mapped[int] = mapped_column(Integer)  # в минимальных единицах (копейки/центы/stars)
    currency: Mapped[str] = mapped_column(String(8))  # RUB / USD / XTR (stars)
    status: Mapped[str] = mapped_column(String(16), default=PaymentStatus.PENDING.value, index=True)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    promo_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship(back_populates="payments")


class PromoKind(str, Enum):
    PERCENT = "percent"        # value = % скидки (10 = -10%)
    DAYS = "days"              # value = бонусных дней сверху
    FIXED_RUB = "fixed_rub"    # value = рублей скидки


class PromoCode(Base):
    """Промокод: даёт скидку % / фиксированную сумму / бонусные дни."""
    __tablename__ = "promo_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(16))  # PromoKind
    value: Mapped[int] = mapped_column(Integer)
    description: Mapped[str | None] = mapped_column(String(255), nullable=True)

    max_uses: Mapped[int | None] = mapped_column(Integer, nullable=True)  # None = безлимит
    used_count: Mapped[int] = mapped_column(Integer, default=0)
    max_uses_per_user: Mapped[int] = mapped_column(Integer, default=1)

    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # CSV codes тарифов, к которым применим (например "1m,3m"). NULL = ко всем.
    applies_to: Mapped[str | None] = mapped_column(String(128), nullable=True)

    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PromoRedemption(Base):
    """Запись о применении промокода — кем и для какого платежа."""
    __tablename__ = "promo_redemptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    promo_id: Mapped[int] = mapped_column(
        ForeignKey("promo_codes.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    payment_id: Mapped[int | None] = mapped_column(
        ForeignKey("payments.id", ondelete="SET NULL"), nullable=True
    )
    discount_amount: Mapped[int | None] = mapped_column(Integer, nullable=True)  # в minor units
    bonus_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tariff_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    redeemed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ReferralReward(Base):
    """Аудит начислений по реферальной программе."""
    __tablename__ = "referral_rewards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    referrer_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    referred_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, unique=True
    )
    payment_id: Mapped[int | None] = mapped_column(
        ForeignKey("payments.id", ondelete="SET NULL"), nullable=True
    )
    days_to_referrer: Mapped[int] = mapped_column(Integer, default=0)
    days_to_referred: Mapped[int] = mapped_column(Integer, default=0)
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
