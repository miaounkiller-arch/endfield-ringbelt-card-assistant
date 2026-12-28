# 明日方舟终末地环带斗牌辅助工具

《明日方舟：终末地》**环带斗牌**（斗地主玩法）本地辅助工具：识别手牌、底牌、对手出牌与三家剩余牌数，按牌型规则给出下一手出牌建议，并附带游戏布局配置工具与视频校准工具。

- 全部识别在**本机内存**中完成：不联网、不读内存、不注入、不自动操作游戏。
- 规则识别与出牌建议**不依赖 AI**；本地模型仅用于可选短点评与辅助定位。
- Windows 便携包**已内置 Python 运行环境**，解压即用。

![牌局助手界面](images/03-assistant.jpg)

## 下载与启动

在 [Releases](../../releases) 下载最新便携包：

| 发行版 | 内容 | 大小 |
| --- | --- | --- |
| **基础包** | 内置 Windows Python 运行时与全部依赖，离线可用；不含 Ollama 脚本 | 约 81 MB |
| **一键包** | 基础包 + `可选AI/` 一键脚本（首次运行联网下载 Ollama 约 2.1 GB 与短点评模型约 1.8 GB） | 约 81 MB |

| 系统 | 启动方式 |
| --- | --- |
| **Windows** | 完整解压后双击 `start.bat`（勿在压缩包预览窗口里直接运行）；先看 `快速开始.txt`，遇到问题双击 `一键自检.bat`（日志在 `logs/`） |
| **macOS / Linux** | 终端执行 `sh start.sh`：有 Python 3 时创建 `.venv` 并联网装依赖；没有时先自动下载便携 Python（约 25~32 MB）到 `runtime/` |
| 已装 Python 3.9+ | `python 启动.py`（macOS / Linux 通常用 `python3`） |

![启动流程](images/01-flow.png)

启动后出现菜单，输入序号进入（直接回车等于选 `1` 牌局助手）：

| 菜单 | 工具 | 默认端口 | 用途 |
| --- | --- | --- | --- |
| 1 | 牌局助手 | 8765 | 识别画面并给出出牌建议 |
| 2 | 游戏配置工具 | 8770 | 编辑各游戏布局 ROI |
| 3 | 视频校准工具 | 本地页面 | 从录屏逐帧框选并导出模板 |

端口被占用时自动改用下一个可用端口，以终端显示的地址为准。

![启动菜单](images/02-menu.png)

## 三个工具

### 牌局助手（默认 8765）

导入截图，或选定 Windows 游戏窗口实时监控，自动识别手牌、底牌、对手出牌与三家牌数，给出推荐、理由、备选与风险提示。点「显示识别框」可叠加各区域识别结果，核对取样位置是否套准。

![识别叠加示例](images/04-overlay.jpg)

- **隐私**：示例截图与 `calibration/` 校准截图中的玩家 ID / UID 均已模糊打码，演示帧在内存中再次打码，识别不受影响。
- **本地模型短点评（可选，默认关闭）**：勾选后由本地 Ollama 文本模型（默认 `qwen2.5:3b-instruct`）异步补一句不超过 50 字的点评；不阻塞监控与识别，超时或输出不合规时自动丢弃，只显示规则建议。

### 游戏配置工具（默认 8770）

切换 / 新建 / 编辑 `游戏配置/*.json`：上传游戏截图后拖拽各区域 ROI 框或直接改坐标，支持本地视觉模型辅助定位。保存后点「设为当前」，**重启牌局助手**生效。

![游戏配置工具](images/05-config-tool.jpg)

换游戏或新增布局的完整步骤见 [切换游戏使用说明](切换游戏使用说明.md)。

### 视频校准工具

本地静态页面：打开录屏 → 逐帧浏览 → 框选牌面角标 → 输入牌点 → 导出模板包（PNG + `calibration_annotations.json`），再运行 `视频校准工具/导入模板.py` 接入识别器。

![视频校准工具](images/06-video-calibrator.jpg)

## 可选本地 AI

基本功能不依赖 AI。可选组件需安装 [Ollama](https://ollama.com) 并保持后台运行：

- 短点评：`ollama pull qwen2.5:3b-instruct`（约 1.8 GB）
- 视觉辅助（视频校准 / 配置工具）：`ollama pull qwen2.5vl:7b`（约 6 GB）

默认地址 `http://127.0.0.1:11434`，可用环境变量 `OLLAMA_URL` 或 `OLLAMA_HOST` 指定其它地址。一键包用户可双击 `可选AI/一键安装Ollama与短点评模型.bat` 自动配置。详见 [可选AI说明.txt](可选AI说明.txt)。

## 常见问题

| 现象 | 处理 |
| --- | --- |
| `start.bat` 提示找不到可用 Python | 使用 Release 便携包并**完整解压**；`runtime\python.exe` 缺失就删掉 `runtime\` 后重新解压；源码目录运行请先执行 `python tools/build_runtime.py`，或安装 Python 3.9+ |
| macOS / Linux 没有 Python | `sh start.sh` 会自动下载便携 Python（需联网与 `curl`/`wget`、`tar`）；失败时手动安装 Python 3.9+，或删除 `runtime/` 后重试 |
| 依赖安装慢或失败 | `python 启动.py install --index-url https://pypi.tuna.tsinghua.edu.cn/simple` |
| 实时监控选不到窗口 | 仅 Windows 支持窗口捕获；确认游戏窗口未最小化并点「刷新窗口列表」；其它系统用演示模式 / 截图导入 |
| AI 识别或短点评失败 | 确认 Ollama 运行中、所需模型已拉取、地址正确；`python 启动.py check` 查看详情，规则建议不受影响 |
| 模板缺失或识别异常 | `python 启动.py check` 检查模板库；必要时执行 `python bootstrap_templates.py` 重建 |
| 示例按钮不显示 | `samples/` 只随便携包分发，源码目录会自动隐藏；直接导入截图或开启演示模式即可 |
| 配置改坏 / 无法切换 | 用游戏配置工具修正，或检查 `游戏配置/当前配置.txt` 与 `*.json` 是否为合法 JSON |

## 目录速览

```
├── start.bat / start.sh        一键入口
├── 启动.py / bootstrap_env.py  启动器（交互菜单 + 子命令）
├── app.py / static/            牌局助手服务与前端
├── recognizer.py / rules.py / advisor.py / monitor.py / window_capture.py  识别、规则与建议
├── AI牌面识别.py / llm_comment.py  可选本地模型（视觉辅助 / 短点评）
├── calibration_service.py / bootstrap_templates.py  截图校准与模板生成
├── game_profile.py / 游戏配置/  游戏布局配置
├── 游戏配置工具/ / 视频校准工具/  配置与校准工具
├── assets/templates/           牌面模板库
├── calibration/                校准截图与标注
├── tests/ / tools/             单元测试、评估与打包脚本
├── 使用说明.md / 切换游戏使用说明.md / 快速开始.txt
├── THIRD_PARTY_NOTICES.txt / licenses/  第三方组件许可
└── LICENSE                     MIT 开源许可
```

## 开发

```sh
python 启动.py assistant      # 启动牌局助手
python 启动.py config         # 启动游戏配置工具
python 启动.py calibrate      # 打开视频校准工具
python 启动.py check          # 运行环境自检
python 启动.py test           # 运行全部单元测试
```

- 评估识别效果：`python tools/evaluate.py`；重建模板：`python bootstrap_templates.py`（需 `calibration/` 校准截图）。
- 构建内置运行时：`python tools/build_runtime.py`（生成 `runtime/`，约 200 MB；`--check` 只校验现有运行时）。
- 打便携包：`python tools/package_portable.py`（默认同时生成基础包与一键包并输出 `.sha256`；`--edition base|oneclick` 只打单包，`--no-runtime` 打源码包）。

## 许可

本项目以 [MIT License](LICENSE) 开源。便携包内置的第三方组件（Python、NumPy、OpenCV、Pillow）遵循各自许可，详见 [THIRD_PARTY_NOTICES.txt](THIRD_PARTY_NOTICES.txt) 与 `licenses/`。
