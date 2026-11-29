"""
統計資料提供者抽象介面
"""

from abc import ABC, abstractmethod
from typing import Optional
from src.models import PlayerStats, Platform


class StatsProvider(ABC):
    """特工戰績提供者抽象基底類別"""

    @abstractmethod
    async def get_player_stats(
        self,
        username: str,
        platform: Platform = Platform.UPLAY,
        debug_raw: bool = False
    ) -> PlayerStats:
        """
        根據使用者名稱與平台獲取特工戰績
        
        :param username: 玩家 Ubisoft/PSN/Xbox 使用者名稱
        :param platform: 遊戲平台
        :param debug_raw: 是否於回傳物件附帶原始完整 API JSON
        :return: 解析並標準化後的 PlayerStats 物件
        """
        pass

    async def close(self) -> None:
        """釋放連線或關閉資源"""
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.close()
