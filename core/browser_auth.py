"""
Ubisoft 本機瀏覽器驗證模組導出 (core/browser_auth.py)
"""

from src.core.browser_auth import (
    BrowserAuthManager,
    get_browser_auth_manager,
    DEFAULT_SESSION_FILE,
    DEFAULT_PROFILE_DIR,
)

__all__ = [
    "BrowserAuthManager",
    "get_browser_auth_manager",
    "DEFAULT_SESSION_FILE",
    "DEFAULT_PROFILE_DIR",
]
