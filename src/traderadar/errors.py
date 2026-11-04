"""Typed application failures surfaced at the CLI boundary."""


class TradeRadarError(Exception):
    """Base application error."""


class ConfigurationError(TradeRadarError):
    """Invalid or unreadable configuration."""


class DatabaseError(TradeRadarError):
    """Database initialization, migration or query failure."""
