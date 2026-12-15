<div align="center">

# 🚀 Skydive-DS

### 超低延迟 Windows 实时 AI 桌面副驾驶 & 无障碍辅助助手
*An open-source, ultra-low-latency Windows AI desktop copilot & accessibility assistant inspired by **OpenAI Skydive**, powered by **DeepSeek V4.1 Flash** and **0.1s offline SenseVoice STT**.*

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Windows 10/11](https://img.shields.io/badge/OS-Windows%2010%2F11-0078D6?style=flat-square&logo=windows&logoColor=white)](#快速开始-quick-start)
[![DeepSeek V4.1 Flash](https://img.shields.io/badge/Model-DeepSeek%20V4.1%20Flash-4D6BFE?style=flat-square)](https://platform.deepseek.com/)
[![SenseVoice 0.1s STT](https://img.shields.io/badge/Offline%20STT-SenseVoice%20~0.15s-10B981?style=flat-square)](#2-推荐下载-01s-离线语音模型sensevoicesmall-onnx)
[![Tests](https://img.shields.io/badge/Tests-29%2F29%20Passed-22C55E?style=flat-square)](#运行单元测试)
[![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square)](LICENSE)

[**✨ 核心亮点**](#-为什么做-skydive-ds) · [**🆚 与 OpenAI Skydive 对比**](#-skydive-ds-vs-openai-skydive-vs-传统-gui-agent) · [**⚡ 实测性能数据**](#-实测效率与延迟数据-benchmarks) · [**♿ 无障碍与应用场景**](#-无障碍与核心适用场景) · [**🏗️ 技术架构**](#️-系统架构) · [**🚀 快速开始**](#-快速开始-quick-start)

</div>

---

## 💡 为什么做 Skydive-DS？

OpenAI 发布的 **Skydive** 展示了桌面 AI 交互的新范式——不再是“聊天框里贴截图”，而是 AI 像坐在你旁边的搭档一样，**看得见屏幕、听得懂插话、操作过程全程透明可见、你动一下鼠标立刻交还控制权**。

但原生 Skydive 存在平台与生态门槛（仅限 macOS / 封闭闭源 / 绑定高价订阅）。**Skydive-DS** 将这套体验完整带到了 **Windows 10/11**，并用 **DeepSeek V4.1 Flash + 0.1 秒离线 SenseVoiceSmall + Windows UIA 精准任务栏定位**，把延迟、成本、透明度与无障碍体验全部推到实用级。

---

## 🆚 Skydive-DS vs OpenAI Skydive vs 传统 GUI Agent

| 对比维度 | **Skydive-DS (本项目)** | **OpenAI Skydive** | **传统桌面 Agent (如标准 Computer Use 脚本)** |
| --- | --- | --- | --- |
| **支持系统** | **Windows 10 / 11 原生**（DPI 3K 屏适配 + Win32 UIA） | 仅 macOS | 多数依赖 Docker/虚拟机沙箱，难以操作真实桌面 |
| **开源与部署** | **100% MIT 开源**，本地运行，零遥测 | 闭源商业软件 | 开源程度不一，配置复杂 |
| **底层视觉模型** | **BYOK（自带 Key）**：DeepSeek V4.1 Flash / OpenCode / 任意 OpenAI 兼容多模态接口 | 绑定 OpenAI 封闭模型 | 通常绑定单一高价 API |
| **视觉响应首字 (TTFT)** | **`~360–620 ms`**（DeepSeek 官方 `deepseek-flash` + `none` 极速档） | 极快（官方云端专链） | 通常 `2–6 s`（无流式逐行执行） |
| **思考深度调节** | **模型全自主动态调节**（`none / low / medium / high`，简单点击 0.5s，写代码/排错自动升档） | 平台内置黑盒 | 多数固定单一推理深度，要么慢要么傻 |
| **语音识别 (STT)** | **本地离线 `0.11–0.24 s`**（SenseVoiceSmall int8 ONNX，中英混说免上传云端） | 云端实时语音 | 多数无语音或依赖高延迟 Whisper (`2–5 s`) |
| **操作透明度** | **100% 人类可见操作**：贝塞尔流光鼠标、真实点击/滚轮、`KEYEVENTF_UNICODE` 实时流式敲字 | 高（原生可视化光效） | 低（经常后台写文件、硬弹窗口，用户看不懂） |
| **视觉壳与无障碍** | **全屏透明光效 Overlay + 左下实时清单 HUD + 默认静音纯视觉反馈**（对听障/聋哑友好） | 原生视觉覆盖层（偏语音交互） | 多数仅命令行黑框，无视觉反馈 |
| **任务栏防误点** | **Windows UIA 实时读取任务栏每个图标精确像素坐标**，告别盲猜点错软件 | 系统级 API | 纯截图猜坐标，小图标易点偏 |
| **复制/粘贴防错** | **剪贴板真相验货闸门**：自动核对剪贴板变化、来源窗口与内容预览，拦截误复制 | 无公开机制 | 无验货，点偏复制按钮会粘错旧内容 |
| **人类随时接管** | **60Hz 物理鼠标偏移监测（秒交控制权）+ 双击 `Esc` 急停 + 语音实时插话打断** | 支持随时接管 | 多为阻塞式执行，难中途打断 |
| **单次复杂任务成本** | **极低（约 ¥0.02～¥0.08 / 6 步跨软件全流程）** | 需付费订阅套餐 | 较高（多轮高分辨率截图消耗大量 Token） |

---

## ⚡ 实测效率与延迟数据（Benchmarks）

以下数据均在普通 Windows 11 轻薄本（Intel Core Ultra + 核显 + 3K `2880×1800` 高分屏、无独立 NVIDIA 显卡、DeepSeek 官方 API `deepseek-flash`）环境下**实测记录**：

### 1. 各核心环节耗时拆解

| 处理阶段 | 优化前 / 常规方案 | **Skydive-DS 实测耗时** | 提升说明 |
| --- | --- | --- | --- |
| **本地离线语音转文字 (STT)** | `faster-whisper-small` (`~1,710–1,960 ms`) | **`111–243 ms`** | 切换非自回归 `SenseVoiceSmall int8 ONNX`，**提速 9～15×**，中英混说准确率更高 |
| **屏幕抓取 + UIA + 任务栏坐标** | 串行执行 (`~150–180 ms`) | **`~75–110 ms`** | 抓屏与 COM 专用线程 UIA/任务栏/窗口枚举**完全并行**，UIA 零额外等待 |
| **视觉模型首字延迟 (TTFT)** | OpenCode 晚高峰 (`~5,000–8,000 ms`) | **`360–620 ms`** | DeepSeek 官方 `deepseek-flash` + HTTP 持久连接 + `1152×720` 轻量帧 + 历史截图剪枝 |
| **单步简单指令响应（开口→鼠标动）** | 先调规划器 (`~3.5–5.0 s`) | **`~0.7–1.1 s`** | 单步搜索/打开直达跳过规划器，SSE 每收到 `\n` 立即边收边执行 |
| **中途语音插话动态改计划** | 终止重头来过 | **`~616 ms`** | `revise_plan(effort="none")` 保留已完成步骤，只重排剩余清单 |
| **鼠标滑行 + 点击动作** | 慢速移动 + 死等 `1.5 s` | **滑行 `110 ms` + 帧差 `85 ms` 收敛** | 贝塞尔流光可见滑行 + 动态画面稳定检测，砍掉无意义 `sleep` |
| **单轮完整闭环（抓屏→决策→操作→稳定）** | `~3.5–8.0 s / 轮` | **`~1.1–1.8 s / 轮`** | 简单界面操作接近真人操作节奏 |

### 2. 复杂端到端真实基准任务实测

> **基准测试指令（6 步跨 4 个软件全自动闭环）**：
> *“先去 Edge 里 Jupiter 点开最新一条英语作业并打开 PDF 附件阅读 → 切到 Chrome 的 Gemini 开新对话发送作业与附件内容 → 等生成完滑到底部精准点击复制并验货 → 打开 Word 新建文档粘贴并保存到桌面 → 在桌面流式编写一个 HTML5 Canvas 小游戏 → 用浏览器打开实际点击试玩得分。”*

| 指标 | 实测结果 |
| --- | --- |
| **全流程端到端总耗时** | **`99.5 秒`**（含阅读 PDF、等待 Gemini 生成长回答、保存文档、手敲 HTML5 小游戏并试玩得分） |
| **剪贴板验货准确率** | 拦截未变化/误复制提问/非 AI 来源网页（单元测试 7/7 场景全覆盖） |
| **语音防误触发与杂音自恢复** | 1 秒停顿自动执行；环境杂音误打断后自动无缝恢复原任务 |
| **自动化单元测试** | **`29 / 29` 全部通过（耗时 `0.34 s`）** |

---

## ♿ 无障碍与核心适用场景

**Skydive-DS** 在设计之初就将**无障碍可用性（Accessibility）**与**透明度**放在第一位：

### 1. 🦻 听障 / 聋哑与言语障碍人士（Deaf, Hard-of-Hearing & Speech-Impaired）
- **视觉优先、默认静音无打扰**：无需听取语音播报，也不必开口说话；按 `Alt+Space` 呼出悬浮框，输入一句自然语言即可全自动代办跨软件任务。
- **全过程状态 100% 可视化**：屏幕四边呼吸流光边框（代表 AI 正在运行）、光标流光尾迹、点击波纹涟漪、实时悬浮字幕气泡、左下角透明 HUD 任务清单（`✅ 已完成 / ▶ 进行中 / ○ 待办`）——**用清晰直观的视觉反馈完全替代声音提示**。
- **消除繁琐跨软件操作障碍**：可代劳查网页资料、辅助整理与润色文字、保存 Word 文档、批量处理日常电脑事务。

### 2. 🦽 上肢行动不便 / 肢体受限与免手办公人士（Motor-Impaired & Hands-Free）
- **全语音免手控制 Windows**：借助 `0.15s` 离线中英混说语音识别，无需触碰键盘鼠标即可完成打开应用、搜索、滚动阅读、输入文字与保存文件。
- **随时插话纠偏**：AI 执行到一半时直接开口（如“不要点那个，去 Edge 搜…”），系统立刻暂停并动态重排步骤；若仅是咳嗽或房间杂音，过滤后自动继续原任务，无需反复重启。

### 3. 👴 老年人与电脑新手（Seniors & Non-Technical Users）
- **不用记快捷键、不怕点错害怕**：像真人在旁边操作一样，每一步鼠标移动和点击都清清楚楚呈现在屏幕上；随时**动一下鼠标或双击 `Esc`** 就能瞬间接管控制权。

### 4. ⚡ 学生、开发者与高效办公人群（Students, Developers & Power Users）
- 跨浏览器资料检索、作业/文献辅助整理、快速流式编写并验证前端原型/HTML5 小游戏；模型按步骤复杂度自主调节思考深度，兼顾 0.5 秒快响应与复杂任务准确度。

---

## 🏗️ 系统架构

```mermaid
flowchart LR
    A["🎙️ 语音输入 (SenseVoiceSmall ~0.15s)\n⌨️ 文字输入 (Alt+Space 悬浮胶囊)"] --> B{"单步直达 or\n任务规划器 Planner"}
    B --> C["并行感知层 (~80ms)"]
    subgraph Parallel ["⚡ 并发零等待采集"]
        C1["📸 1152×720 高速抓屏\n+ 原生像素刻度尺"]
        C2["🪟 Windows UIA 前台控件\n+ 任务栏精确图标坐标"]
    end
    C --> C1 & C2
    C1 & C2 --> D["🧠 DeepSeek V4.1 Flash\n流式 SSE + 自主思考深度 (none/low/med/high)"]
    D --> E["⚡ 流式 DSL 边收边执行\n贝塞尔流光鼠标 · 滚轮 · Unicode 流式打字"]
    E --> F["🛡️ 双重安全与验货闸门\n剪贴板真相审计 · 防死循环熔断 · 60Hz 鼠标接管"]
    F --> G["🔄 事件驱动帧差稳定检测 (85ms)"]
    G --> C
```

---

## 🚀 快速开始（Quick Start）

### 环境要求
- **系统**：Windows 10 / Windows 11
- **Python**：3.11+
- **模型接口**：[DeepSeek 官方 API](https://platform.deepseek.com/)（推荐 `deepseek-flash`，实测 TTFT `~0.5s`），或 OpenCode Zen / Go、任意 OpenAI 兼容多模态 API

### 1. 克隆仓库并安装依赖

```powershell
git clone https://github.com/zzm1234560621-prog/skydive-ds.git
cd skydive-ds

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. （推荐）下载 0.1s 离线语音模型（SenseVoiceSmall ONNX）

免费离线运行，无需上传语音到任何云端服务器（约 239MB，ModelScope 镜像数秒即可下载完成）：

```powershell
.\.venv\Scripts\python.exe -c "
import pathlib, httpx
dest = pathlib.Path('.models/sense-voice-int8')
dest.mkdir(parents=True, exist_ok=True)
repo = 'pengzhendong/sherpa-onnx-sense-voice-zh-en-ja-ko-yue'
with httpx.Client(follow_redirects=True, timeout=120.0) as c:
    for fn in ('model.int8.onnx', 'tokens.txt'):
        with c.stream('GET', f'https://modelscope.cn/models/{repo}/resolve/master/{fn}') as r:
            r.raise_for_status()
            with (dest / fn).open('wb') as f:
                for chunk in r.iter_bytes(1024 * 1024):
                    f.write(chunk)
print('SenseVoiceSmall downloaded!')
"
```

### 3. 配置 API Key
- 复制 `config.example.json` 为 `config.json` 并填入 `api_key`；
- 或直接启动软件，点击顶部悬浮胶囊右上角 **「设置」** 填写 Key，并点击 **「测试连接 & 测速 (TTFT)」** 验证延迟。
- *提示：`config.json` 已加入 `.gitignore`，绝不会被 Git 提交。*

### 4. 启动 Skydive-DS
- **推荐管理员启动**（防止 Windows UIPI 拦截对 Edge / Chrome / 系统窗口的键鼠操作）：双击 `start_admin.bat`
- **普通启动**：双击 `start.bat` 或运行 `.\.venv\Scripts\python.exe -m skydive_ds.main`

### 5. 常用交互与快捷键
| 操作 | 功能 |
| --- | --- |
| **`Alt + Space`** | 全局呼出 / 隐藏顶部悬浮指令胶囊 |
| **`🎤 语音`** | 开启/关闭 0.1s 离线实时语音监听（说完停顿 1 秒自动执行，中途可随时插话） |
| **移动物理鼠标 / 双击 `Esc`** | 瞬间交还控制权并释放全部按键 |
| **`▶ 继续` / `+ 新任务` / `✕`** | 手动登录/接管后无缝续跑、清空当前任务、彻底退出程序（每次重启软件也会自动重置为空白任务） |

---

## 🧪 运行单元测试

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

---

## 📁 项目结构

```text
skydive-ds/
├── skydive_ds/
│   ├── main.py          # 入口、DPI 感知、系统托盘与全局热键
│   ├── agent.py         # 核心编排器（并行抓屏+UIA、剪贴板验货闸门、动态推理、防死循环）
│   ├── capture.py       # 高速抓屏、原生像素刻度尺、事件驱动帧差收敛
│   ├── uia.py           # Windows UIA 前台控件与任务栏精确图标像素坐标
│   ├── executor.py      # Win32 SendInput 贝塞尔滑行鼠标、滚轮、Unicode 流式打字与接管守卫
│   ├── dsl.py           # 极简流式 DSL 协议与克制停手边界规则
│   ├── planner.py       # 模型自主任务规划与中途动态重排
│   ├── memory.py        # 4 层上下文记忆、意图分类与滚动压缩
│   ├── llm_client.py    # 持久连接多模态流式客户端（DeepSeek / OpenCode / Custom）
│   ├── voice.py         # SenseVoiceSmall (0.1s) / Whisper 离线 STT、滞后 VAD 与杂音自恢复
│   ├── overlay.py       # PyQt6 全屏透明流光 Overlay、悬浮胶囊、左下 HUD 与设置面板
│   ├── hardware.py      # 硬件检测与 Cloud / iGPU / NVIDIA 档位自适应
│   ├── cache.py         # 本地技能指纹缓存
│   └── config.py        # 配置数据模型与持久化
├── tests/               # 29 项单元测试（DSL、内存、规划、剪贴板验货、语音 VAD、任务栏 UIA）
├── start_admin.bat      # 管理员无黑窗一键启动
├── start.bat            # 普通一键启动
├── config.example.json  # 配置模板（不含密钥）
└── requirements.txt
```

---

## 🔒 安全与隐私

- 程序完全在你的本机运行，仅在执行决策时向你自行配置的模型接口发送压缩后的当前屏幕截图；离线语音识别（SenseVoiceSmall / Whisper）全程本地处理，不上传任何录音。
- 涉及登录密码、支付、敏感删除等操作时自动暂停交由人类操作；任何时刻移动鼠标或双击 `Esc` 均可毫秒级强制接管。

## 📄 License

本项目基于 [MIT License](LICENSE) 开源，欢迎 Star、Issue 与 PR！
