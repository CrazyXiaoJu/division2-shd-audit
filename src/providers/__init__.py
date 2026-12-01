"""
戰績資料提供者模組
"""

from src.providers.base import StatsProvider
from src.providers.mock_provider import MockProvider
from src.providers.ubi_provider import (
    UbiServicesProvider,
    CircuitBreakerError,
    UbisoftAuthError,
    PlayerNotFoundError,
    UbisoftAPIError,
)
from src.providers.ubi_config import UBI_APP_ID, DEFAULT_USER_AGENT

__all__ = [
    "StatsProvider",
    "MockProvider",
    "UbiServicesProvider",
    "CircuitBreakerError",
    "UbisoftAuthError",
    "PlayerNotFoundError",
    "UbisoftAPIError",
    "UBI_APP_ID",
    "DEFAULT_USER_AGENT",
]
