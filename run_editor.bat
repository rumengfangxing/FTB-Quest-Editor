@echo off
setlocal
cd /d "%~dp0"

echo ================================================================
echo   FTB Quests 任务书高保真可视化编辑器
echo   支持将任何整合包文件夹直接拖拽到本脚本图标启动！
echo ================================================================

if "%~1"=="" goto run_default

set "TARGET=%~1"
if "%TARGET:~0,1%"=="-" goto run_with_args

echo [+] 检测到传入的整合包目录: "%TARGET%"
python server.py --pack "%TARGET%"
goto done

:run_with_args
python server.py %*
goto done

:run_default
python server.py

:done
if errorlevel 1 (
    echo.
    echo [!] 启动遇到异常，按任意键关闭窗口...
    pause > nul
)
