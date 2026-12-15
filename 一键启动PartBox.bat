@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

title PartBox v3.4.0

echo ==============================================
echo   PartBox v3.4.0 一键启动脚本
echo ==============================================
echo.

set "PY_CMD="
where python >nul 2>nul && set "PY_CMD=python"
if "%PY_CMD%"=="" (
    where py >nul 2>nul && set "PY_CMD=py -3"
)

if "%PY_CMD%"=="" (
    echo [错误] 未检测到 Python，请先安装 Python 3.10 及以上版本并勾选 Add to PATH。
    echo.
    pause
    exit /b 1
)

echo [1/3] 检查运行依赖...
%PY_CMD% -c "import fastapi, uvicorn, pydantic, httpx, pypdf, PIL" >nul 2>nul
if errorlevel 1 (
    echo [提示] 检测到缺少依赖，正在自动安装 requirements.txt ...
    %PY_CMD% -m pip install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo [错误] 依赖安装失败，请检查网络或手动执行: %PY_CMD% -m pip install -r requirements.txt
        pause
        exit /b 1
    )
)

echo [2/3] 正在启动 PartBox 本地服务，稍后将自动打开浏览器...
echo [3/3] 保持本窗口开启即可使用，按 Ctrl+C 可停止服务。
echo.
%PY_CMD% run.py --open

if errorlevel 1 (
    echo.
    echo [错误] PartBox 启动异常，请查看上方报错信息。
    pause
)
endlocal
