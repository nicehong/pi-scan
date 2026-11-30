@echo off
chcp 65001 >nul
rem PI-Scan 빌드 도구(Python 3.12, Inno Setup 6, Tesseract+한국어, WebView2) 자동 준비
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup_build_env.ps1" %*
if errorlevel 1 (echo. & echo *** 준비 실패 - 위 메시지를 확인하세요 *** & pause & exit /b 1)
exit /b 0
