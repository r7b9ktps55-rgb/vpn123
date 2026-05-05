"""Применение промокодов к тарифам — расчёт цен после скидки и бонусных дней."""
from __future__ import annotations

from dataclasses import dataclass

from bot.config import Tariff
from bot.database.models import PromoCode, PromoKind


@dataclass
class TariffWithDiscount:
    """Тариф после применения промокода. Сохраняем оба значения, чтобы показывать «было/стало»."""

    code: str
    label: str
    days_orig: int
    days_final: int
    price_rub_orig: int
    price_rub_final: int
    price_stars_orig: int
    price_stars_final: int
    price_usd_orig: float
    price_usd_final: float
    discount_amount_rub: int  # сколько рублей сэкономили
    bonus_days: int  # сколько дней добавилось

    @property
    def has_discount(self) -> bool:
        return self.price_rub_final < self.price_rub_orig or self.bonus_days > 0


def apply_promo(t: Tariff, promo: PromoCode | None) -> TariffWithDiscount:
    """Применяет промокод к тарифу. Если промокод None — возвращает тариф без скидки."""

    rub = t.price_rub
    stars = t.price_stars
    usd = t.price_usd
    days = t.days
    discount_rub = 0
    bonus_days = 0

    if promo is not None:
        kind = (promo.kind or "").lower()
        value = int(promo.value or 0)

        if kind == PromoKind.PERCENT.value and 0 < value < 100:
            mult = (100 - value) / 100
            new_rub = max(1, int(round(t.price_rub * mult)))
            new_stars = max(1, int(round(t.price_stars * mult)))
            new_usd = max(0.01, round(t.price_usd * mult, 2))
            discount_rub = t.price_rub - new_rub
            rub = new_rub
            stars = new_stars
            usd = new_usd

        elif kind == PromoKind.FIXED_RUB.value and value > 0:
            new_rub = max(1, t.price_rub - value)
            ratio = new_rub / t.price_rub if t.price_rub > 0 else 1.0
            new_stars = max(1, int(round(t.price_stars * ratio)))
            new_usd = max(0.01, round(t.price_usd * ratio, 2))
            discount_rub = t.price_rub - new_rub
            rub = new_rub
            stars = new_stars
            usd = new_usd

        elif kind == PromoKind.DAYS.value and value > 0:
            bonus_days = value
            days = t.days + value

    return TariffWithDiscount(
        code=t.code,
        label=t.label,
        days_orig=t.days,
        days_final=days,
        price_rub_orig=t.price_rub,
        price_rub_final=rub,
        price_stars_orig=t.price_stars,
        price_stars_final=stars,
        price_usd_orig=t.price_usd,
        price_usd_final=usd,
        discount_amount_rub=discount_rub,
        bonus_days=bonus_days,
    )
