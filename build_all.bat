@echo off
chcp 65001 >nul
rem 빌드 도구 준비 + 빌드를 한 번에 (처음 한 번은 설치 확인 창이 뜰 수 있음)
cd /d "%~dp0"
call tools\setup_build_env.bat || exit /b 1
call build.bat
pause
