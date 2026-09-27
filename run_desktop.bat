@echo off
chcp 65001 >nul
cd /d "E:\EmarrCoSys"
echo بدء تشغيل تطبيق إعمار ليبيا...
echo.
echo 1. تثبيت pywebview (إذا لم يكن مثبتاً)...
pip install pywebview --quiet 2>nul
echo.
echo 2. تشغيل السيرفر وفتح التطبيق...
python desktop_app.py
pause