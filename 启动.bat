@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ============================================
echo   CineFinder 本地视频检索与剪辑
echo ============================================
echo.
echo 正在启动服务，请稍候...
echo 启动后浏览器会自动打开界面
echo 关闭此窗口即可停止服务
echo.
start "" http://127.0.0.1:8765
python -m cinefinder.server --port 8765
pause
