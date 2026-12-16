<div align="center">

# 🚀 Skydive-DS

### 把 OpenAI Skydive 搬到 Windows —— 超低延迟 Windows 原生实时 AI 桌面副驾驶
### OpenAI Skydive for Windows — Ultra-Low-Latency Native Windows AI Desktop Copilot

*Built natively for **Windows 10/11** · Inspired by **OpenAI Skydive** · Powered by **DeepSeek V4.1 Flash** & **0.1s Offline SenseVoice STT***

[![Latest Release](https://img.shields.io/github/v/release/zzm1234560621-prog/skydive-ds?style=flat-square&color=0EA5E9&label=Download%20Release)](https://github.com/zzm1234560621-prog/skydive-ds/releases/latest)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Windows 10/11](https://img.shields.io/badge/Windows-10%2F11%20Tested-0078D6?style=flat-square&logo=windows&logoColor=white)](#快速开始)
[![macOS Experimental](https://img.shields.io/badge/macOS-Experimental%20%2F%20Untested-64748B?style=flat-square&logo=apple&logoColor=white)](#跨平台支持说明windows--macos--linux)
[![Linux Experimental](https://img.shields.io/badge/Linux-Experimental%20%2F%20Untested-64748B?style=flat-square&logo=linux&logoColor=white)](#跨平台支持说明windows--macos--linux)
[![DeepSeek V4.1 Flash](https://img.shields.io/badge/Model-DeepSeek%20V4.1%20Flash-4D6BFE?style=flat-square)](https://platform.deepseek.com/)
[![SenseVoice ~0.15s](https://img.shields.io/badge/Offline%20STT-SenseVoice%20~0.15s-10B981?style=flat-square)](#快速开始)
[![MCP Server](https://img.shields.io/badge/MCP-Stdio%20Server%20Ready-8B5CF6?style=flat-square)](#-mcp-server-模式接入-claude-code--cursor--codex--antigravity)
[![License: MIT](https://img.shields.io/badge/License-MIT-F59E0B?style=flat-square)](LICENSE)

<h3>
  <a href="#-中文文档">🇨🇳 中文文档</a> &nbsp;|&nbsp; <a href="#-english-documentation">🇺🇸 English</a>
</h3>

</div>

---

# 🇨🇳 中文文档

## ❤️ 项目初衷（Origin Story）

这个项目最直接的初衷很简单：**看到 OpenAI 发布 Skydive 非常惊艳，但它只能在 macOS 上用——所以我们想让 Windows 用户也能原生用上同样丝滑的 Skydive 体验！**

OpenAI Skydive 第一次展示了“真正好用的桌面 AI”该有的样子：AI 不再被困在聊天框里，而是像坐在你身边的搭档一样，看得见整个屏幕、听得懂随时插话、每一步鼠标移动都清清楚楚、动一下鼠标就立刻交还控制权。但现实是：
- **OpenAI Skydive 仅支持 macOS**，且闭源、门槛高；
- 全球绝大多数日常电脑用户——包括学生、办公族、长辈，以及**听障/聋哑、言语或上肢行动不便的人群**——用的都是 **Windows**。

因此我们专门针对 **Windows 10/11 原生底层（Win32 SendInput、Windows UIA 任务栏定位、3K 高分屏 DPI 适配、UIPI 权限处理）** 从零打造了 **Skydive-DS**：用开源、极低成本的 **DeepSeek V4.1 Flash** + **0.1 秒离线 SenseVoiceSmall**，把 Skydive 级体验完整带到 Windows，同时通过默认静音纯视觉反馈和离线免手语音控制，兼顾无障碍辅助与日常效率。

---

## 🆚 Skydive-DS vs OpenAI Skydive vs 传统 GUI Agent

| 对比维度 | **Skydive-DS (本项目)** | **OpenAI Skydive** | **传统桌面 Agent (标准 Computer Use)** |
| --- | --- | --- | --- |
| **支持系统** | **Windows 10 / 11 原生实测**（+ 实验性 macOS / Linux 构建，未真机测试） | 仅 macOS | 多数依赖 Docker/虚拟机，难操控真实桌面 |
| **开源与部署** | **100% MIT 开源**，本地运行，零遥测 | 闭源商业软件 | 配置繁琐，多为命令行脚本 |
| **底层视觉模型** | **BYOK（自带 Key）**：DeepSeek V4.1 Flash / OpenCode / 任意 OpenAI 兼容多模态接口 | 绑定 OpenAI 封闭生态 | 通常绑定单一高价 API |
| **视觉首字延迟 (TTFT)** | **`~360–620 ms`**（DeepSeek 官方 `deepseek-flash` + `none` 极速档） | 极快（官方专链） | 通常 `2–6 s`（无逐行流式执行） |
| **思考强度调节** | **模型全自主动态调节**（`none / low / medium / high`，简单操作 0.5s，复杂写码自动升档） | 黑盒不可控 | 多数固定单一思考深度 |
| **语音识别 (STT)** | **本地离线 `0.11–0.24 s`**（SenseVoiceSmall int8 ONNX，中英混说不上传云端） | 云端实时语音 | 多数无语音或 Whisper 慢达 `2–5 s` |
| **操作透明度** | **100% 人类可见操作**：贝塞尔流光鼠标、真实点击/滚轮、`KEYEVENTF_UNICODE` 实时流式敲字 | 高（原生光效） | 低（常后台悄悄写文件、硬弹窗口） |
| **无障碍设计** | **默认静音纯视觉反馈（听障/聋哑友好）+ 离线免手语音控制（肢体不便友好）** | 偏语音交互 | 几乎无无障碍交互壳 |
| **任务栏防误点** | **Windows UIA 实时提取底部任务栏所有图标精确像素坐标**，告别点错软件 | 系统级接口 | 纯截图猜坐标，小图标易误点 |
| **复制/粘贴防错** | **剪贴板真相验货闸门**：核对变化、来源窗口与内容预览，拦截误复制 | 无公开机制 | 点偏复制按钮仍会盲目粘错旧内容 |
| **人类随时接管** | **60Hz 鼠标偏移秒接管 + 双击 `Esc` 急停 + 语音实时插话（杂音误打断自动续跑）** | 支持随时接管 | 阻塞式执行，难中途纠偏 |
| **复杂任务单次成本** | **约 ¥0.02～¥0.08 / 6 步跨软件全流程** | 需付费订阅套餐 | 较高（多轮高清图消耗大） |

---

## ⚡ 实测效率与延迟数据

以下数据均在普通 Windows 11 轻薄本（Intel Core Ultra + 核显 + 3K `2880×1800` 屏、无独立 NVIDIA 显卡、DeepSeek 官方 `deepseek-flash` API）环境下**真实测得**：

| 处理阶段 | 优化前 / 常规方案 | **Skydive-DS 实测耗时** | 核心优化手段 |
| --- | --- | --- | --- |
| **离线语音转文字 (STT)** | `faster-whisper-small` (`~1,710–1,960 ms`) | **`111–243 ms`（流式投机复用意为 `0 ms`）** | `SenseVoiceSmall int8 ONNX` 边说边出实时字幕，停顿瞬间复用结果 |
| **抓屏 + UIA + 任务栏坐标** | 串行 `mss` (`~150–180 ms`) | **DXGI 原始帧 `0.2–13 ms` · 全流程 `~64 ms`** | Windows 原生 DXGI GPU 抓屏（`71KB` 轻帧）+ 专用 COM 线程并行 UIA |
| **小按钮二次精瞄 (ROI Zoom)** | 整图缩放模糊易点偏 | **3K 原生像素局部高清放大** | 支持 `ZOOM` 指令与未响应自动触发，直接标注全局坐标 |
| **视觉模型首字延迟 (TTFT)** | 代理晚高峰 (`~5,000–8,000 ms`) | **`360–620 ms`** | DeepSeek 官方长连接 + `1152×720` 轻量帧 + 历史截图剪枝 |
| **单步简单指令响应（说完→鼠标动）** | 先调规划器 (`~3.5–5.0 s`) | **`~0.7–1.1 s`** | 简单搜索/打开 0ms 跳过规划器，SSE 逐行流式执行 |
| **中途插话动态改计划** | 中断重头来过 | **`~616 ms`** | `revise_plan(effort="none")` 保留已完成步骤只重排剩余 |
| **单轮操作闭环（抓屏→决策→动作→稳定）** | `~3.5–8.0 s / 轮` | **`~1.1–1.8 s / 轮`** | `110 ms` 贝塞尔滑行 + `85 ms` 动态帧差收敛 |
| **6 步跨 4 软件端到端基准任务** | — | **`99.5 秒`全自动闭环** | Edge 读 PDF → Chrome Gemini → 验货复制 → Word 保存 → 流式写 HTML5 游戏 → 浏览器试玩得分 |
| **自动化单元测试** | — | **`33 / 33` 通过** | 覆盖 DXGI/ROI Zoom、MCP Server、流式 STT、剪贴板验货、任务栏 UIA |

---

## ♿ 无障碍与核心适用场景

1. **🦻 听障 / 聋哑与言语障碍人士**：
   - 默认静音纯视觉交互，无需听声音或开口说话；输入一句自然语言即可自动完成多软件任务。
   - 屏幕四周呼吸流光、鼠标流光尾迹、点击涟漪、悬浮字幕气泡与左下角透明 HUD 实时步骤清单（`✅ / ▶ / ○`），**完全用视觉替代听觉反馈**。
2. **🦽 上肢行动受限 / 肢体不便与免手办公人士**：
   - 全程通过 `0.15s` 离线中英混说语音操控整个 Windows 桌面，支持中途随时插话改计划；环境杂音误打断后自动无缝续跑原任务。
3. **👴 老年人与电脑新手**：
   - 不用记快捷键、不搞看不懂的后台黑箱脚本，全程 100% 人类可见鼠标与流式打字操作；随时动一下鼠标或双击 `Esc` 即可秒级夺回控制权。
4. **⚡ 学生、开发者与高效办公人群**：
   - 跨软件查资料、文档整理、快速流式编写并实测前端小工具/小游戏，模型自主切换思考深度兼顾速度与智商。

---

## 🏗️ 系统架构

```mermaid
flowchart LR
    A["🎙️ Offline Voice (SenseVoice ~0.15s)\n⌨️ Text Input (Alt+Space Capsule)"] --> B{"Fast Single-Step or\nAutonomous Planner"}
    B --> C["Parallel Perception (~80ms)"]
    subgraph Parallel ["⚡ Concurrent Zero-Wait Sensing"]
        C1["📸 1152×720 Fast Capture\n+ Native Pixel Coordinate Ruler"]
        C2["🪟 Windows UIA Foreground\n+ Exact Taskbar Icon Coords"]
    end
    C --> C1 & C2
    C1 & C2 --> D["🧠 DeepSeek V4.1 Flash\nStreaming SSE + Self-Driven Effort (none/low/med/high)"]
    D --> E["⚡ Line-by-Line Streaming DSL Executor\nBezier Glow Cursor · Smooth Scroll · Unicode Live Typing"]
    E --> F["🛡️ Safety & Verification Gate\nClipboard Truth Audit · Anti-Loop Breaker · 60Hz Takeover Guard"]
    F --> G["🔄 Event-Driven Frame-Diff Waiter (85ms)"]
    G --> C
```

---

## 🚀 快速开始

### 跨平台支持说明（Windows / macOS / Linux）

> [!WARNING]
> **重要说明**：本项目在 **Windows 10 / 11** 上完成了完整实机开发与端到端测试。**macOS 与 Linux 版本目前为实验性自动构建版本（Experimental），作者本人没有在 macOS 或 Linux 真机上实际测试过**，可能存在权限提示、DPI 坐标偏差、Wayland 限制或快捷键兼容问题。欢迎 macOS / Linux 用户反馈 Issue 或提交 PR 一起完善！

| 平台 | 测试状态 | 安装包 / 压缩包 | 备注与依赖要求 |
| --- | --- | --- | --- |
| **Windows 10 / 11 (x64)** | ✅ **主力实测** | `Setup.exe` / `Portable.zip` | 原生 DXGI 抓屏 + Win32 SendInput + UIA 任务栏定位，开箱即用 |
| **macOS (Apple Silicon `arm64`)** | ⚠️ **实验性（作者未测试）** | `macOS-arm64-Experimental.dmg` / `.zip` | 需在「系统设置 → 隐私与安全性」授予**屏幕录制**、**辅助功能**与**麦克风**权限；首次打开若提示未签名需右键「打开」 |
| **Linux (x64)** | ⚠️ **实验性（作者未测试）** | `Linux-x64-Experimental.tar.gz` | 建议 **X11** 桌面会话；剪贴板与窗口切换建议安装 `xclip`、`xdotool`、`wmctrl`、`libportaudio2` |

### 方式一：下载安装包（推荐 · 免装 Python！）
1. 前往 **[GitHub Releases 最新版本](https://github.com/zzm1234560621-prog/skydive-ds/releases/latest)** 下载对应平台版本：
   - **Windows（已实测）**：`Skydive-DS-v0.3.1-Windows-x64-Setup.exe`（标准安装程序）或 `Portable.zip`（绿色便携版）
   - **macOS（实验性·未测试）**：`Skydive-DS-v0.3.1-macOS-arm64-Experimental.dmg`（拖入 Applications 即可）或 `.zip`
   - **Linux（实验性·未测试）**：`Skydive-DS-v0.3.1-Linux-x64-Experimental.tar.gz`（解压后运行 `./install.sh` 或直接启动 `./Skydive-DS`）
2. 启动后点击悬浮条 **「设置」** 填入你的 [DeepSeek 官方 API Key](https://platform.deepseek.com/) 即可使用。
3. 首次点击 `🎤 语音` 时会自动下载 0.1s 离线 `SenseVoiceSmall` 语音模型，无需任何命令行操作！

### 方式二：从源码运行（开发者 · Windows / macOS / Linux）
- **环境要求**：Windows 10/11（已实测）或 macOS / Linux（实验性·未测试）· Python 3.11+ · DeepSeek 官方或 OpenCode API Key

### 1. 克隆并安装依赖
```powershell
git clone https://github.com/zzm1234560621-prog/skydive-ds.git
cd skydive-ds

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. 下载 0.1s 离线语音模型（SenseVoiceSmall ONNX，推荐）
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

### 3. 配置与启动
- 复制 `config.example.json` 为 `config.json` 填入 `api_key`（或在程序顶部点 **「设置」** 填写并测速）。
- **推荐管理员启动**（防止 Windows UIPI 拦截浏览器操作）：双击 `start_admin.bat`；普通启动双击 `start.bat`。

### ⌨️ Skydive 风格全局快捷键（原生 Win32 `RegisterHotKey`，可在「设置 → 全局快捷键」自定义）

| 快捷键 | 功能说明 | 对应 OpenAI Skydive |
| --- | --- | --- |
| **`Alt + Space`** | 呼出 / 隐藏悬浮胶囊；**运行中按下瞬间暂停并聚焦输入框**（Win32 底层拦截，不弹系统菜单） | `Control / Option + Space` |
| **`Ctrl + Shift + Space`** | 全局一键开关 0.1s 离线实时语音监听（`🎤 语音`） | 语音开关 |
| **`Esc × 2`**（0.9 秒内） | 全局毫秒级急停并安全释放全部按键 | 1 秒内双击 `Esc` 急停 |
| **`Ctrl + Alt + R`** | 人工登录/接管完成后一键「▶ 继续」无缝续跑 | 续跑控制 |
| **`Ctrl + Alt + N`** | 一键清空上下文开始「+ 新任务」 | 新建会话 |
| **`Ctrl + Alt + H`** | 显示 / 隐藏左下角透明实时 HUD 面板 | HUD 开关 |

### 🔌 MCP Server 模式（接入 Claude Code / Cursor / Codex / Antigravity）

Skydive-DS 内置轻量零额外依赖的 **stdio MCP Server**（提供 `skydive_screenshot`、`skydive_zoom`、`skydive_click`、`skydive_type`、`skydive_hotkey`、`skydive_scroll`、`skydive_read_clipboard`、`skydive_list_windows` 共 8 个工具），任意支持 MCP 的外部编程 Agent 都可直接可视化操控你的 Windows 桌面：

```json
{
  "mcpServers": {
    "skydive-ds": {
      "command": "C:\\path\\to\\skydive-ds\\.venv\\Scripts\\python.exe",
      "args": ["-m", "skydive_ds.mcp_server"]
    }
  }
}
```

### 运行单元测试
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

---
---

# 🇺🇸 English Documentation

## ❤️ Origin Story — Why We Built Skydive-DS

Our core motivation is simple: **we saw OpenAI unveil Skydive and loved it — but it only runs on macOS. We built Skydive-DS primarily so that anyone on Windows can natively enjoy the same fluid, real-time Skydive desktop experience.**

OpenAI Skydive showed what a real desktop AI partner should feel like — seeing your screen, understanding live mid-task interruptions, making every cursor movement visible, and yielding control the millisecond you touch your mouse. Yet:
- **OpenAI Skydive is macOS-only**, closed-source, and locked behind commercial subscriptions;
- The vast majority of everyday PC users worldwide — students, office workers, seniors, and **deaf / hard-of-hearing, speech-impaired, and motor-impaired users** — run **Windows**.

So we engineered **Skydive-DS natively for Windows 10/11** (Win32 `SendInput`, live Windows UIA taskbar coordinates, 3K DPI scaling, UIPI elevation support), combining **DeepSeek V4.1 Flash** for sub-second low-cost vision reasoning with **0.1s offline SenseVoiceSmall ONNX** and a **silent visual-first overlay** for both everyday productivity and accessibility.

---

## 🆚 Skydive-DS vs OpenAI Skydive vs Traditional GUI Agents

| Dimension | **Skydive-DS (This Project)** | **OpenAI Skydive** | **Traditional GUI Agents** |
| --- | --- | --- | --- |
| **Operating System** | **Native Windows 10 / 11 (Tested)** + Experimental macOS & Linux builds *(Untested by author)* | macOS only | Often Docker/VM-only; fragile on real desktops |
| **License & Privacy** | **100% MIT Open Source**, runs locally, zero telemetry | Closed-source commercial app | Mixed; often complex setup |
| **Vision Model** | **BYOK**: DeepSeek V4.1 Flash / OpenCode / any OpenAI-compatible VLM | Locked to OpenAI models | Usually locked to high-cost APIs |
| **Vision TTFT** | **`~360–620 ms`** (Official DeepSeek `deepseek-flash`, `effort="none"`) | Ultra-fast (proprietary cloud) | Typically `2–6 s` (non-streaming) |
| **Reasoning Effort** | **100% Model-Driven Dynamic Scaling** (`none / low / medium / high`) | Proprietary black box | Fixed effort (either slow or brittle) |
| **Speech-to-Text (STT)** | **Local Offline `0.11–0.24 s`** (SenseVoiceSmall int8 ONNX, CN+EN mixed) | Cloud voice only | Usually none or slow `2–5 s` Whisper |
| **Visible Human UX** | **100% Authentic Visible GUI Actions**: Bezier glow cursor, real clicks/scrolls, `KEYEVENTF_UNICODE` live streaming typing | High (native macOS overlay) | Low (silent background scripts/file writes) |
| **Accessibility** | **Silent visual-first mode (Deaf / HoH friendly) + 0.15s hands-free voice (Motor-impaired friendly)** | Voice-centric overlay | Minimal or CLI-only |
| **Taskbar Precision** | **Live Windows UIA Taskbar Coordinate Injection (`Shell_TrayWnd`)** — zero adjacent-icon misclicks | OS-level APIs | Screenshot guessing; frequent misclicks |
| **Copy/Paste Integrity** | **Clipboard Truth Audit Gate**: verifies delta, source window & text preview before advancing | Undisclosed | Blind copy/paste; silent stale pastes |
| **Human Takeover** | **60Hz physical mouse divergence guard + double-`Esc` kill switch + voice barge-in (auto-resumes on noise false-alarm)** | Instant takeover | Blocking loops; hard to interrupt |
| **Cost per Complex Task** | **~$0.003–$0.01 USD** per 6-step cross-app workflow | Paid subscription | High (repeated full-res frames) |

---

## ⚡ Measured Benchmarks

All measurements were recorded live on a standard Windows 11 laptop (Intel Core Ultra + integrated graphics, `2880×1800` 3K display, **no discrete NVIDIA GPU**, Official DeepSeek `deepseek-flash` API):

| Pipeline Stage | Baseline / Before | **Skydive-DS Measured** | Optimization |
| --- | --- | --- | --- |
| **Local Offline STT** | `faster-whisper-small` (`~1,710–1,960 ms`) | **`111–243 ms` (`0 ms` speculative reuse)** | Streaming `SenseVoiceSmall int8 ONNX` shows live captions while speaking & reuses cached transcript on pause |
| **Capture + UIA + Taskbar Coords** | Sequential `mss` (`~150–180 ms`) | **DXGI raw `0.2–13 ms` · Full `~64 ms`** | Native Windows DXGI GPU capture (`71KB` frame) in parallel with dedicated COM UIA thread |
| **Tiny Icon ROI Zoom** | Full-screen downscale misclicks | **Native 3K Local Zoom Crop** | Explicit `ZOOM` DSL + auto-zoom on stagnation with global pixel coordinate labels |
| **Multimodal Vision TTFT** | Proxy peak (`~5,000–8,000 ms`) | **`360–620 ms`** | Official DeepSeek keep-alive SSE + `1152×720` JPEG + history image pruning |
| **Single-Step Command Latency** | Planner roundtrip (`~3.5–5.0 s`) | **`~0.7–1.1 s`** | Simple search/open bypasses Planner (`0 ms`); line-by-line SSE execution |
| **Mid-Task Voice Re-Planning** | Restart from scratch | **`~616 ms`** | `revise_plan(effort="none")` preserves completed steps & rewrites only remaining ones |
| **Per-Turn Action Loop** | `~3.5–8.0 s / turn` | **`~1.1–1.8 s / turn`** | `110 ms` Bezier glide + `85 ms` event-driven frame-diff settling |
| **6-Step Cross-App E2E Benchmark** | — | **`99.5 s` end-to-end** | Edge PDF read → Chrome Gemini → verified Copy → Word save → live-typed HTML5 game → browser playtest |
| **Unit Test Suite** | — | **`33 / 33` passed** | Covers DXGI/ROI Zoom, MCP Server, streaming STT, clipboard audit, taskbar UIA |

---

## ♿ Accessibility & Real-World Use Cases

- **🦻 Deaf, Hard-of-Hearing & Speech-Impaired Users**: Runs silently by default (`tts_mode="off"`). Type plain natural language in the floating capsule (`Alt+Space`) and track every single action visually through the glowing screen border, cursor comet trail, click ripples, action bubbles, and bottom-left live Checklist HUD (`✅ / ▶ / ○`) — **100% visual feedback with zero audio dependency**.
- **🦽 Motor-Impaired & Hands-Free Users**: Full Windows desktop control via `0.15s` offline Mandarin+English speech recognition (`SenseVoiceSmall`), with live mid-action voice barge-in and automatic task resumption if background noise triggers a false alarm.
- **👴 Seniors & Non-Technical Users**: No shortcuts or hidden menus to memorize. Every click, scroll, and keystroke happens visibly like a human helper — move the physical mouse or double-tap `Esc` at any moment to take over immediately.
- **⚡ Students, Developers & Power Users**: Automate cross-browser research, document drafting, and live-typed interactive prototypes while letting the model dynamically scale its own reasoning effort (`none / low / medium / high`).

---

## 🚀 Quick Start (English)

> [!WARNING]
> **Platform Support Disclaimer**: **Windows 10/11** is the primary, fully tested platform. **macOS and Linux packages are experimental CI builds and have NOT been tested by the author on real macOS or Linux machines.** They may require manual OS permission grants (Screen Recording, Accessibility, Microphone on macOS; X11 + `xclip`/`xdotool`/`wmctrl` on Linux) or have platform-specific rough edges. Community testing, issues, and PRs are very welcome!

### Option A: Prebuilt Software Downloads (Recommended — No Python Required!)
Download from **[GitHub Releases](https://github.com/zzm1234560621-prog/skydive-ds/releases/latest)**:
- **Windows 10/11 x64 (✅ Tested)**: `Skydive-DS-v0.3.1-Windows-x64-Setup.exe` or `Portable.zip`
- **macOS Apple Silicon `arm64` (⚠️ Experimental · Untested by author)**: `Skydive-DS-v0.3.1-macOS-arm64-Experimental.dmg` or `.zip` — grant **Screen Recording**, **Accessibility**, and **Microphone** permissions in *System Settings → Privacy & Security* (right-click → Open on first launch for unsigned builds).
- **Linux x64 (⚠️ Experimental · Untested by author)**: `Skydive-DS-v0.3.1-Linux-x64-Experimental.tar.gz` — extract and run `./install.sh` or `./Skydive-DS` (X11 recommended; install `xclip`, `xdotool`, `wmctrl`, `libportaudio2` for best compatibility).

Launch **Skydive-DS**, open **Settings**, and paste your DeepSeek / OpenCode API key. Clicking `🎤 语音` (Mic) automatically downloads the 0.1s offline `SenseVoiceSmall` speech model on first use.

### Option B: Run from Source (Developers — Windows / macOS / Linux)
1. **Install dependencies** (Python 3.11+; Windows-only `dxcam`/`comtypes` are auto-skipped on macOS/Linux via PEP 508 markers):
   ```powershell
   git clone https://github.com/zzm1234560621-prog/skydive-ds.git
   cd skydive-ds
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
2. **(Optional, recommended) Download 0.1s offline `SenseVoiceSmall` ONNX weights** (~239MB) using the Python snippet in [Step 2 above](#2-下载-01s-离线语音模型sensevoicesmall-onnx推荐).
3. **Configure API Key**: Copy `config.example.json` → `config.json` and fill in your DeepSeek / OpenCode API key (or configure it inside the in-app **Settings** dialog with built-in TTFT latency test).
4. **Launch**: Double-click `start_admin.bat` (recommended so Windows UIPI permits input to elevated browsers) or `start.bat`.
5. **Global Shortcuts (Native Win32 `RegisterHotKey`, customizable in Settings)**:
   - **`Alt + Space`**: Toggle floating capsule — or **instantly pause & focus input** if a task is running (mirrors OpenAI Skydive's `Control/Option + Space`, cleanly swallowed so Windows never pops up the window system menu).
   - **`Ctrl + Shift + Space`**: Globally toggle 0.1s offline voice listening.
   - **Double-tap `Esc`** (within 0.9s) or **move physical mouse**: Instant emergency stop & handover.
   - **`Ctrl + Alt + R`** / **`Ctrl + Alt + N`** / **`Ctrl + Alt + H`**: Resume task / New blank task / Toggle bottom-left HUD.
6. **Run Tests**: `.\.venv\Scripts\python.exe -m pytest -v`

---

## 📁 Project Structure

```text
skydive-ds/
├── skydive_ds/
│   ├── main.py          # App entrypoint, DPI awareness, tray & Win32 global hotkeys
│   ├── hotkeys.py       # Native Win32 RegisterHotKey manager (Alt+Space / voice / resume / HUD) + pynput fallback
│   ├── mcp_server.py    # Zero-dependency stdio MCP Server (8 Windows desktop tools)
│   ├── agent.py         # Orchestrator (parallel DXGI+UIA, ROI Zoom, clipboard audit gate, dynamic effort)
│   ├── capture.py       # DXGI GPU capture (<13ms) with mss fallback, 3K ROI Zoom & frame-diff waiter
│   ├── uia.py           # Windows UIA foreground controls & exact taskbar icon pixel coordinates
│   ├── executor.py      # Win32 SendInput Bezier cursor, smooth scroll, Unicode live typing & 60Hz takeover guard
│   ├── dsl.py           # Ultra-compact streaming DSL & strict stop-boundary rules
│   ├── planner.py       # Autonomous checklist planner & mid-task dynamic re-planner
│   ├── memory.py        # 4-layer context memory, utterance routing & rolling compaction
│   ├── llm_client.py    # Persistent SSE multimodal client (DeepSeek / OpenCode / OpenAI-compatible)
│   ├── voice.py         # SenseVoiceSmall (~0.15s) / Whisper offline STT, hysteresis VAD & noise auto-resume
│   ├── overlay.py       # PyQt6 click-through glow Overlay, top Capsule, bottom-left HUD & Settings UI
│   ├── hardware.py      # Hardware detection & Cloud / iGPU / NVIDIA profile tuning
│   ├── cache.py         # Local skill fingerprint cache
│   └── config.py        # Typed config & provider presets
├── tests/               # 37 unit tests
├── start_admin.bat      # Windowless elevated launcher
├── start_mcp.bat        # Stdio MCP server launcher
├── start.bat            # Standard launcher
├── config.example.json  # Clean config template (no secrets)
└── requirements.txt
```

## 🔒 Security & Privacy

- Runs 100% locally on your Windows PC. Only compressed screen frames are sent to your configured VLM endpoint; offline voice recognition (`SenseVoiceSmall` / `Whisper`) never uploads audio to the cloud.
- Sensitive flows (login, payment, destructive actions) pause for human control; moving the mouse or double-tapping `Esc` immediately halts execution and releases all keys.

## 📄 License

Released under the [MIT License](LICENSE). Stars, issues, and PRs are warmly welcome!
