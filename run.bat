@echo off
REM Echo 启动脚本 - 在项目目录双击或命令行运行
cd /d %~dp0
if not exist .venv\Scripts\python.exe (
  echo [echo] 未找到 .venv, 先创建并安装依赖...
  python -m venv .venv
  .venv\Scripts\python.exe -m pip install -r requirements.txt
)
.venv\Scripts\python.exe main.py
if errorlevel 1 pause
