"""Инициализация БД и фабрика сессий."""
from __future__ import annotations

import logging

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from bot.config import settings
from bot.database.models import Base

logger = logging.getLogger(__name__)

engine = create_async_engine(settings.DATABASE_URL, echo=False, pool_pre_ping=True)
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


# Простые ALTER TABLE для добавления колонок к существующим таблицам.
# (Для SQLite без Alembic — самый практичный путь.)
# Каждый кортеж: (table, column_def). Если колонка уже есть — SQLite кинет
# OperationalError "duplicate column name", мы её просто проглотим.
_LIGHTWEIGHT_MIGRATIONS = [
    ("payments", "promo_code VARCHAR(32)"),
    ("users", "referral_reward_granted BOOLEAN DEFAULT 0 NOT NULL"),
    ("vpn_keys", "server_id INTEGER REFERENCES servers(id)"),
]


async def _apply_lightweight_migrations() -> None:
    async with engine.begin() as conn:
        for table, col_def in _LIGHTWEIGHT_MIGRATIONS:
            try:
                await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_def}"))
                logger.info("migration: %s ← %s", table, col_def)
            except Exception as exc:
                msg = str(exc).lower()
                if "duplicate column" in msg or "already exists" in msg:
                    continue  # уже было — норм
                logger.warning("migration %s failed: %s", col_def, exc)


async def _ensure_default_server() -> None:
    """Создаёт первый Server из текущих настроек .env, если в БД серверов ещё нет.
    Привязывает все существующие ключи к этому серверу."""
    from bot.database.models import Server, VpnKey

    async with AsyncSessionLocal() as session:
        existing = (await session.execute(select(Server).limit(1))).scalar_one_or_none()
        if existing:
            return

        # SSH-настройки берём из старых .env-полей VPN_*
        if settings.VPN_SSH_KEY_PATH:
            auth_kind = "key"
            key_path = settings.VPN_SSH_KEY_PATH
            password = None
        elif settings.VPN_SSH_PASSWORD:
            auth_kind = "password"
            key_path = None
            password = settings.VPN_SSH_PASSWORD
        else:
            auth_kind = "key"
            key_path = None
            password = None

        srv = Server(
            name=f"🌐 {settings.VPN_HOST}",
            host=settings.VPN_HOST,
            ssh_port=settings.VPN_SSH_PORT,
            ssh_user=settings.VPN_SSH_USER,
            ssh_auth=auth_kind,
            ssh_key_path=key_path,
            ssh_password=password,
            awg_config_path=settings.AWG_CONFIG_PATH,
            awg_interface=settings.AWG_INTERFACE,
            awg_endpoint=settings.endpoint,
            awg_client_dns=settings.AWG_CLIENT_DNS,
            is_active=True,
            is_visible=True,
            is_default=True,
            notes="Автоматически создан при миграции из .env",
        )
        session.add(srv)
        await session.commit()
        await session.refresh(srv)
        logger.info("создан сервер по умолчанию: id=%s host=%s", srv.id, srv.host)

        # Привязываем все существующие ключи к этому серверу
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE vpn_keys SET server_id = :sid WHERE server_id IS NULL"),
                {"sid": srv.id},
            )


async def init_db() -> None:
    """Создаёт таблицы, если их ещё нет, и применяет лёгкие миграции."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await _apply_lightweight_migrations()
    try:
        await _ensure_default_server()
    except Exception:
        logger.exception("ensure_default_server failed")


async def get_session() -> AsyncSession:
    return AsyncSessionLocal()
