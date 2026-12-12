@echo off
chcp 65001 >nul
setlocal
set "SKILL=%~dp0skills\qq-wechat-task-collector"
set "CLI=%SKILL%\scripts\collector.py"
if not exist "%CLI%" (
  echo [错误] 找不到 collector.py：%CLI%
  pause
  exit /b 1
)
where python >nul 2>nul
if errorlevel 1 (
  py -3 "%CLI%" settings
) else (
  python "%CLI%" settings
)
if errorlevel 1 pause
endlocal
