"""Lifecycle states for local technical opportunity monitoring."""

from enum import StrEnum


class WatchState(StrEnum):
    WATCHING = "WATCHING"
    DEVELOPING = "DEVELOPING"
    TECHNICAL_CONFIRMED = "TECHNICAL_CONFIRMED"
    INVALIDATED = "INVALIDATED"
    EXPIRED = "EXPIRED"
    CLOSED = "CLOSED"


ACTIVE_STATES = ("WATCHING", "DEVELOPING", "TECHNICAL_CONFIRMED")
