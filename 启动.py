"""明日方舟终末地环带斗牌辅助工具 · 跨平台环境引导与统一启动器（仅使用标准库）。

在任意设备上首次运行都会自动：
    1. 优先使用便携包内置的 Python 运行环境（Windows，免装 Python）
    2. 否则创建项目专用虚拟环境（.venv；若该目录来自其它平台则自动改用 .venv-<平台>）
       并安装 requirements.txt 中的运行依赖
    3. 启动对应工具（牌局助手 / 游戏配置工具 / 视频校准工具）或运行环境自检

用法：
    python 启动.py                 显示交互菜单（start.bat / start.sh 默认进入）
    python 启动.py assistant       启动环带斗牌牌局助手（默认 8765，占用时自动 +1）
    python 启动.py config          启动游戏配置工具（默认 8770）
    python 启动.py calibrate       浏览器打开视频校准工具（本地静态页面）
    python 启动.py check           运行环境自检
    python 启动.py install         仅创建虚拟环境并安装/修复依赖
    python 启动.py test            运行全部单元测试

选项：
    --no-browser        启动服务时不自动打开浏览器
    --index-url URL     pip 安装所使用的镜像源，例如 https://pypi.tuna.tsinghua.edu.cn/simple
    --no-menu           无子命令时只显示帮助、不进入交互菜单
"""
from __future__ import annotations

from bootstrap_env import main

if __name__ == "__main__":
    raise SystemExit(main())
