@echo off
setlocal
pushd "%~dp0" || exit /b 1

where.exe /q pyw.exe
if errorlevel 1 goto pythonw
start "" pyw.exe -3 -m backend.launcher
goto done

:pythonw
where.exe /q pythonw.exe
if errorlevel 1 goto missing
start "" pythonw.exe -m backend.launcher

:done
popd
exit /b 0

:missing
popd
chcp 65001 >nul
echo 未找到 Python。请安装 Python 3.9 至 3.12，并启用 Python 启动器或将 Python 添加到 PATH。
pause
exit /b 1
