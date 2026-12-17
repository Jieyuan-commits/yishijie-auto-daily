@echo off
chcp 65001 >nul
setlocal
pushd "%~dp0"
set "PYTHONUTF8=1"

if defined YISHIJIE_PYTHON goto use_env
where py >nul 2>nul
if not errorlevel 1 goto use_py
where python >nul 2>nul
if not errorlevel 1 goto use_python
echo [错误] 未找到 Python。请安装 Python 3.10 或更高版本，或设置环境变量 YISHIJIE_PYTHON。
set "RC=1"
goto finish

:use_env
"%YISHIJIE_PYTHON%" bot.py %*
set "RC=%ERRORLEVEL%"
goto finish

:use_py
py -3 bot.py %*
set "RC=%ERRORLEVEL%"
goto finish

:use_python
python bot.py %*
set "RC=%ERRORLEVEL%"

:finish
if "%~1"=="" pause
popd
exit /b %RC%
