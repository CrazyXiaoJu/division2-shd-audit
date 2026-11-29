@echo off
chcp 65001 >nul
title SHD-Audit 本機官方瀏覽器驗證啟動器
echo ========================================================
echo  SHD-Audit - Ubisoft Connect 官方本機獨立視窗登入
echo ========================================================
echo.
echo 正在啟動本機官方 Chromium 視窗導向登入頁...
echo 請在開啟的視窗中登入您的 Ubisoft 帳號。
echo 登入完成後系統將自動擷取憑證並自動關閉視窗。
echo.
cd /d "%~dp0"
python login_browser.py
echo.
echo ========================================================
echo 執行完畢，按任意鍵關閉此視窗...
pause >nul
