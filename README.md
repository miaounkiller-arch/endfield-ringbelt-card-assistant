# 明日方舟终末地环带斗牌辅助工具

> 本地运行的《明日方舟：终末地》环带斗牌（斗地主玩法）辅助工具：识别手牌、底牌、对手出牌与三家剩余牌数，给出下一手出牌建议。全识别在本机完成，不联网、不自动操作游戏。
>
> **快速开始**：Windows 双击 `start.bat`；macOS / Linux 执行 `sh start.sh`；或运行 `python 启动.py`。首次启动会自动创建虚拟环境并安装依赖。
>
> 便携 zip 可在 [Releases](../../releases) 下载；完整图文说明见下方（与 `使用说明.md` 同步）。

本地运行的《明日方舟：终末地》**环带斗牌**（斗地主玩法）辅助工具：识别手牌、底牌、对手出牌与三家剩余牌数，结合牌型规则给出下一手出牌建议；同时附带游戏布局配置工具和视频手动校准工具。全部识别在**本机内存**中完成，不联网、不自动操作游戏。

![启动流程](images/01-flow.png)

> **图 1**：一个便携 zip 拷到任意设备，三步启动——解压 → 按系统启动 → 从菜单选工具；首次启动自动准备运行环境。

---

## 0. 直接用便携包（zip，推荐分发）

已打好的 **`明日方舟终末地环带斗牌辅助工具-便携包-YYYYMMDD.zip`**（与项目目录同级，约 6 MB）可直接复制到任意设备使用：

1. 解压后会得到 `明日方舟终末地环带斗牌辅助工具/` 目录（内含启动器、三个工具、游戏配置、模板与校准截图；**不含 `.venv`**）。
2. Windows 双击 `start.bat`；macOS / Linux 执行 `sh start.sh`；或 `python 启动.py`。
3. 首次启动会自动创建虚拟环境并联网安装依赖（约几十 MB），完成后即可离线使用。
4. 需要重新打包时（如更新后）：在项目环境执行 `python tools/package_portable.py`（可选 `--out 路径.zip`、`--name 顶层目录名`），会自动校验关键入口、模板完整性与无缓存残留。

---

## 1. 不同设备怎么启动

| 系统 | 启动方式 |
|---|---|
| **Windows** | 双击 `start.bat` |
| **macOS / Linux** | 终端进入本目录后执行 `sh start.sh`（也可 `chmod +x start.sh` 后执行 `./start.sh`） |
| 任意系统（已装 Python） | `python 启动.py` 或 `python bootstrap_env.py`（macOS/Linux 通常用 `python3`） |

启动后出现菜单：

![启动菜单](images/02-menu.png)

> **图 2**：启动菜单（首次运行会先自动创建 `.venv` 并装依赖）；输入序号即可进入，直接回车等于选 `1` 牌局助手。

- **首次运行**：自动创建项目虚拟环境并安装依赖（需联网，约几十 MB；之后启动只需 1~2 秒）。
- **端口**：默认 8765（牌局助手）/ 8770（游戏配置工具）；若被占用会自动改用下一个可用端口，并在终端显示实际地址。
- `start.bat` / `start.sh` 支持直接带子命令，例如 `start.bat assistant`、`sh start.sh check`。

### 环境要求

- **Python 3.9 及以上**（推荐 3.10~3.13，64 位）。Windows 安装时勾选 `Add python.exe to PATH`。
- 不需要手动 `pip install`，不需要 Node.js。
- 实时窗口捕获依赖 Windows API：**仅 Windows 可用**；macOS / Linux 上可用「演示模式」、截图导入和视频校准工具，其余功能不受影响。
- 支持中文目录 / 中文用户名下的运行（图片读写已做 Unicode 路径适配）。

---

## 2. 命令行子命令（启动器）

```
python 启动.py                 交互菜单
python 启动.py assistant       启动牌局助手（自动选端口、打开浏览器）
python 启动.py config          启动游戏配置工具
python 启动.py calibrate       浏览器打开视频校准工具
python 启动.py check           运行环境自检
python 启动.py install         仅创建虚拟环境并安装/修复依赖
python 启动.py test            运行全部单元测试
```

通用选项：

- `--no-browser`：启动服务时不自动打开浏览器
- `--index-url URL`：pip 使用指定镜像源
- `--no-menu`：无子命令时只显示帮助

> macOS / Linux 下请把上面示例里的 `python` 换成 `python3`。也可以直接 `python 启动.py 助手` / `配置` / `校准` / `自检` / `安装`（支持中文别名）。

---

## 3. 三个工具界面一览

### 3.1 环带斗牌牌局助手（默认 8765）

导入截图（或 Windows 下选定游戏窗口实时监控），自动识别手牌、底牌、对手出牌与三家牌数，并按牌型规则给出下一手建议、理由、备选与风险提示。

![牌局助手界面](images/03-assistant.jpg)

> **图 3**：牌局助手（点击“对局中”示例、开启短点评后）：左侧为当前画面预览，右侧显示规则推荐“放弃 / 不出”及决策理由、备选方案与风险提示，下方绿色卡片为本地模型补充的一句策略点评；再往下是「截图导入校准」面板。

**隐私**：演示模式读取的实机截图与 `calibration/` 中的校准截图均已对玩家 ID 与 UID 做模糊打码，且演示帧在内存中再次打码；牌面与牌数识别不受影响。

**本地模型短点评（可选，默认关闭）**：勾选实时监控区的「本地模型短点评」，并确认右侧模型名（默认 `qwen2.5:3b-instruct`）。规则引擎先算出合法操作，再由后台线程异步请本地 Ollama 文本模型补一句不超过 50 字的点评，**不阻塞监控与识别**；模型不得提出合法候选之外的出牌，超时或输出不合规时自动丢弃、只显示规则建议。可通过「重新生成」手动触发一次。

点「显示识别框」可叠加各区域识别框与结果，用来核对取样位置是否套准：

![识别叠加示例](images/04-overlay.jpg)

> **图 4**：识别叠加示例帧：手牌 `BJ SJ 2 A K Q Q J J 10 9 8 6 5`、底牌 `Q A Q`、对手出牌 `A K Q J 10 9`（目标 right）、三家牌数 `17 / 11 / 14`，底部为对齐参数与诊断。

### 3.2 游戏配置工具（默认 8770）

切换 / 新建 / 编辑 `游戏配置/*.json` 布局配置；上传一张该游戏截图，画面上叠加各区域 ROI 框，可直接拖拽重画或在右侧改坐标，支持本地模型辅助定位。

![游戏配置工具](images/05-config-tool.jpg)

> **图 5**：游戏配置工具：左侧切换配置、中间为截图与可拖拽的 ROI 框、右侧编辑区域坐标与牌面参数；保存后点「设为当前」，再重启牌局助手生效。

> 说明：`游戏配置/` 下目前是「明日方舟终末地环带斗牌」默认布局；用环境变量 `DOUDIZHU_PROFILE` 可指定其他配置。**换游戏 / 新增游戏布局的完整步骤见 [切换游戏使用说明](切换游戏使用说明.md)。**

### 3.3 视频校准工具（本地页面）

纯本地静态页面，浏览器打开即用：打开录屏 → 逐帧浏览 → 框选牌面角标 → 输入牌点 → 导出模板包（PNG + `calibration_annotations.json`），再运行 `视频校准工具/导入模板.py` 接入识别器。

![视频校准工具](images/06-video-calibrator.jpg)

> **图 6**：视频校准工具：左侧为视频逐帧画面，右侧可框选角标、填写牌点与区域类型、导出模板；「AI 辅助识别」可调用本地 Ollama 视觉模型预识别（可选）。

---

## 4. 本地 AI 辅助（可选）

基本识别与出牌决策**不依赖 AI**（纯本地 OpenCV 模板匹配 + 规则引擎，不联网）。可选的本地模型用于：

- **牌局助手「本地模型短点评」**（文本模型 `qwen2.5:3b-instruct`）：在规则推荐基础上补一句策略点评，异步执行、超时自动回退，不改变规则结论
- 视频校准工具的「AI 识别当前帧」（视觉模型 `qwen2.5vl:7b`，自动预标注手牌、底牌、牌数、出牌）
- 游戏配置工具的「AI 辅助定位」（视觉模型 `qwen2.5vl:7b`，粗估各区域坐标）

启用步骤：

1. 安装 [Ollama](https://ollama.com) 并保持其后台运行；
2. 按需拉取模型（只需一次）：短点评用 `ollama pull qwen2.5:3b-instruct`（约 1.8GB），视觉辅助用 `ollama pull qwen2.5vl:7b`（约 6GB）；
3. 默认地址 `http://127.0.0.1:11434` 即可直接使用；短点评的模型名可在页面上改，单次超时默认 5 秒。

自定义 Ollama 地址（例如另一台机器 / 不同端口）：

- **视频校准工具**：页面里「Ollama 地址」输入框，修改后保存在本机浏览器；
- **牌局助手 / 配置工具 / 环境自检**：设置环境变量 `OLLAMA_URL`（或 `OLLAMA_HOST`），如 `http://192.168.1.5:11434`（也可只写 `192.168.1.5:11434`）：

```bat
:: Windows CMD
set OLLAMA_URL=http://192.168.1.5:11434
python 启动.py assistant
```

```powershell
# Windows 命令行
$env:OLLAMA_URL="http://192.168.1.5:11434"; python 启动.py assistant
```

```sh
# macOS / Linux
OLLAMA_URL=http://192.168.1.5:11434 python3 启动.py assistant
```

运行 `python 启动.py check` 或 `python 环境自检.py` 会检测 Ollama 连通性和已装模型。

---

## 5. 拷贝到另一台设备

- 直接拷贝整个 `明日方舟终末地环带斗牌辅助工具` 目录，或者使用第 0 节的便携包；**`.venv` 可以不带**，首次启动会自动重建。
- 如果把 `.venv` 一起拷走也没问题：启动器发现它不是当前平台的，会自动改用 `.venv-win32` / `.venv-linux` / `.venv-darwin` 并新建，不会破坏原目录，也不会因为原虚拟环境的绝对路径失效而报错。
- 需要一起带上的数据：
  - `游戏配置/`（`*.json` 与 `当前配置.txt`）
  - `assets/templates/`（模板库 `manifest.json` 与 PNG）
  - `calibration/`（校准截图；如做过截图导入校准，还有 `annotations.json`）
  - `static/`、`视频校准工具/`、`游戏配置工具/`、`images/` 等都属于工具本体，跟着目录一起拷贝
- 换设备后首次运行需联网装依赖（OpenCV / NumPy / Pillow）；离线设备可提前在有网环境创建好 `.venv` 再拷贝（仅限相同系统/架构）。

---

## 6. 常见问题

| 现象 | 处理 |
|---|---|
| 双击 `start.bat` 提示找不到 Python | `start.bat` 会优先用项目 `.venv`，再依次检测 `py -3`、真正可运行的 `python`、常见安装目录；若都不可用，请安装官网 Python 3.9+ 并勾选 `Add python.exe to PATH`。从 Microsoft Store 安装的 `python` 是占位程序，会导致启动失败，请改用官网版本 |
| 依赖安装慢或失败 | 使用镜像：`python 启动.py install --index-url https://pypi.tuna.tsinghua.edu.cn/simple`（也可设置 `PIP_INDEX_URL`）；先检查网络/代理 |
| Linux 提示创建虚拟环境失败 | 安装 venv 组件：`sudo apt install python3-venv`；若缺 pip：`python3 -m ensurepip --upgrade` |
| 启动后端口不是 8765 | 8765 被占用，启动器已自动换端口；以终端显示的地址为准 |
| 实时监控选不到窗口 | 非 Windows 系统不支持真实窗口捕获（用演示模式 / 截图导入 / 视频校准工具）；Windows 下确认游戏窗口未最小化，点「刷新窗口列表」 |
| AI 识别失败 / 提示连接失败 | 确认 Ollama 正在运行、所需模型已拉取（视觉辅助需 `qwen2.5vl:7b`，短点评需 `qwen2.5:3b-instruct`）、地址正确；运行 `python 启动.py check` 查看详情 |
| 短点评显示「已回退规则」或一直「生成中」 | 本地 Ollama 未运行、模型名未拉取或响应超过 5 秒；规则建议不受影响，可点「重新生成」或关闭开关 |
| 模板缺失或识别全部异常 | 运行 `python 启动.py check` 看模板库检查结果；必要时重新生成：项目环境 python 运行 `bootstrap_templates.py` |
| 配置改坏 / 无法切换 | 用「游戏配置工具」修正，或检查 `游戏配置/当前配置.txt` 与 `游戏配置/*.json` 是否合法 JSON |
| 页面空白或脚本没加载 | 确认浏览器打开的是终端显示的完整地址（含自动换过的端口） |
| 识别完预览图上一直有“正在识别…”遮罩 | 已修复（加载遮罩的 `hidden` 样式）；若旧版本遇到，刷新页面或更新到新版 |

---

## 7. 目录速览

```
明日方舟终末地环带斗牌辅助工具/
├── start.bat / start.sh          一键入口（Windows / macOS·Linux）
├── 启动.py / bootstrap_env.py    统一启动器（菜单 + 子命令）
├── 环境自检.py                   环境体检（标准库，独立可运行）
├── requirements.txt              运行依赖清单（自动安装到 .venv）
├── 使用说明.md / 切换游戏使用说明.md  使用文档（含 images/ 配图）
├── images/                       说明配图（信息图 + 界面截图 + 识别叠加图）
├── image_io.py                   中文路径安全的图片读写（替代 cv2.imread/imwrite）
├── app.py                        牌局助手服务（+ static/ 前端）
├── recognizer.py / rules.py / advisor.py / monitor.py / window_capture.py
├── AI牌面识别.py                 本地视觉模型接口（Ollama，可选）
├── llm_comment.py                本地模型短点评（异步、可选，默认关闭）
├── calibration_service.py        截图导入校准
├── bootstrap_templates.py        模板生成（基于 assets/templates 与 calibration）
├── game_profile.py               游戏布局配置加载器
├── 游戏配置/                     各游戏布局配置（可扩展新游戏）
├── 游戏配置工具/                 配置编辑工具（服务端 + 页面）
├── 视频校准工具/                 视频手动校准工具（静态页面 + 导入模板.py）
├── assets/templates/             牌面模板库（manifest.json + PNG）
├── calibration/                  校准截图与校准标注
├── static/                       牌局助手前端页面
├── tests/                        单元测试
└── tools/                        评估脚本、便携打包脚本等辅助工具
```

### 进阶 / 开发者

- 直接使用项目环境运行脚本（不经过启动器）：
  - Windows：`.venv\Scripts\python.exe app.py --host 127.0.0.1 --port 8765`
  - macOS / Linux：`.venv/bin/python app.py --host 127.0.0.1 --port 8765`
  - 游戏配置工具：把脚本换成 `游戏配置工具/游戏配置工具.py`（默认端口 8770）
- 运行测试：`python 启动.py test`
- 评估：项目环境执行 `tools/evaluate.py`；重建模板：项目环境执行 `bootstrap_templates.py`（需 `calibration/` 下校准截图）
- 打便携包：项目环境执行 `python tools/package_portable.py`（默认输出到项目上级目录 `明日方舟终末地环带斗牌辅助工具-便携包-YYYYMMDD.zip`）
