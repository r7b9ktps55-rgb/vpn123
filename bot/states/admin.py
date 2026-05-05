"""FSM-состояния для админ-панели."""
from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class BroadcastStates(StatesGroup):
    waiting_audience = State()
    waiting_text = State()
    waiting_confirm = State()


class UserSearchStates(StatesGroup):
    waiting_query = State()


class ExtendStates(StatesGroup):
    waiting_days = State()


class BonusStates(StatesGroup):
    waiting_days = State()
