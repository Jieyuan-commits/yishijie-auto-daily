@echo off
chcp 65001 >nul
pushd "%~dp0"
call "%~dp0启动脚本.cmd" preflight %*
popd
pause
