# Skydive-DS

> **基于 DeepSeek V4.1 Flash 打造的 Windows 超低延迟实时 AI 桌面副驾驶与无障碍辅助助手**
> *An ultra-low-latency Windows AI desktop copilot & accessibility assistant inspired by OpenAI Skydive, powered by DeepSeek V4.1 Flash and 0.1s offline SenseVoice speech recognition.*

[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Platform Windows 11](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?logo=windows&logoColor=white)](#快速开始)
[![License MIT](https://img.shields.io/badge/License-MIT-22C55E.svg)](LICENSE)

---

## 🌟 适用人群与核心用途（Use Cases & Accessibility）

**Skydive-DS** 不仅是一个面向效率人群的桌面 AI Agent，更致力于成为**人人可用的无障碍电脑操作桥梁**：

### 1. 🦻 听障 / 聋哑与言语障碍人士（Deaf, Hard-of-Hearing & Speech-Impaired Users）
- **纯文字驱动 + 全程可视反馈（默认静音无打扰）**：无需听取语音提示、也无需开口说话，在顶部悬浮胶囊输入一句自然语言即可自动完成跨软件任务。
- **每一步操作“看得见”**：激活时屏幕四周亮起呼吸流光边框，鼠标沿平滑弧线移动并带有流光尾迹、点击涟漪、动作提示气泡；左下角常驻透明 HUD 实时显示当前步骤清单（`✅ / ▶ / ○`）、正在操作的窗口与状态日志，**完全用视觉替代听觉反馈**。
- **降低多步骤沟通与办事成本**：可协助整理网页资料、将内容喂给 AI 润色/总结、整理并保存 Word/文本文件，减少繁琐界面跳转。

### 2. 🦽 上肢行动受限 / 肢体不便与免手办公人士（Motor-Impaired & Hands-Free Users）
- **全语音免手操控整台电脑**：内置 **0.1～0.2 秒极速离线中英混说语音识别（SenseVoiceSmall ONNX）**，全程动口不动手即可打开软件、搜索信息、滚动浏览、编辑与保存文档。
- **实时语音插话打断与动态改计划（Barge-in）**：AI 执行中途随时开口纠正或变更需求（如“不要去那个软件，去 Edge 搜…”），系统瞬间暂停并动态重排剩余步骤；若仅是环境杂音或咳嗽，过滤后自动无缝恢复原任务。

### 3. 👴 老年人与电脑新手（Seniors & Non-Technical Users）
- **用大白话指挥电脑，不用背快捷键**：像请身边的人帮忙一样说出需求，全程以**100% 正常人类的可见点击、滚轮与打字方式**操作（不搞看不懂的后台静默脚本），直观透明、安全感强。
- **随时一键夺回控制权**：只要物理移动鼠标超过阈值或双击 `Esc`，AI 在毫秒内交还控制权并安全释放所有按键。

### 4. ⚡ 学生、开发者与高效办公人群（Students, Developers & Power Users）
- **跨软件自动化流水线**：例如自动查看网页作业及附件 → 发送给网页 AI 整理 → 核对复制内容 → 粘贴保存到 Word 文档 → 流式编写并测试 HTML5 小工具/小游戏。
- **模型自主动态调节思考深度**：简单点击/搜索采用 `reasoning_effort="none"` 实现 **~0.5 秒极速响应**；复杂阅读、排错或编写代码由模型自主切换 `low / medium / high` 思考强度。

---

## ✨ 核心特性与技术亮点

| 模块 | 核心实现 |
| --- | --- |
| **Skydive 视觉交互壳** | 全屏透明点击穿透 Overlay（呼吸边框 + 光标流光尾迹 + 点击涟漪 + 顶部软件提示横幅）+ 顶部悬浮胶囊（`Alt+Space` 呼出）+ 左下角实时 HUD 清单与遥测面板 |
| **极速全链路优化** | 抓屏与 Windows UIA / 任务栏坐标**并行采集**（UIA 零额外等待）、`1152×720` 轻量视觉帧 + 历史截图剪枝 + 动态帧差收敛等待 + `~0.5s` DeepSeek 首字流式执行 |
| **0.1～0.2s 离线语音引擎** | 首选阿里通义 **SenseVoiceSmall (int8 ONNX / sherpa-onnx)** 离线中英混说识别（`~120-240ms`），自动降级 `faster-whisper`；内置自适应底噪校准、双阈值迟滞 VAD、1 秒停顿自动发送、环境杂音误打断自动续跑 |
| **任务栏精准 UIA 坐标** | 每轮通过 Windows UIA 读取底部任务栏（`Shell_TrayWnd`）所有应用图标的真实名称与像素坐标，告别盲猜点错图标 |
| **剪贴板真相验货闸门** | 复制前后自动比对剪贴板内容、来源窗口与预览文本；拦截未变化、空剪贴板、误复制自己提问、误复制非目标网页或未验货盲目跳过 |
| **4 层上下文与安全接管** | 持久工作记忆（`MEM`）、结构化操作轨迹、滚动上下文压缩、单任务内随时暂停/点「▶ 继续」续跑；每次重启软件自动重置任务，杜绝旧任务残留；`KEYEVENTF_UNICODE` 可见流式打字不污染剪贴板 |
| **多硬件档位自适应** | `cloud`（默认云端主力，轻薄本零压力）、`igpu`（核显混合）、`nvidia`（CUDA 独显加速） |

---

## 🚀 快速开始（Quick Start）

### 环境要求
- **操作系统**：Windows 10 / Windows 11
- **Python**：3.11 或以上
- **API Key**：[DeepSeek 官方 API](https://platform.deepseek.com/)（推荐 `deepseek-flash`，TTFT ~0.5s）或 OpenCode Zen / Go / 任意 OpenAI 兼容视觉模型接口

### 1. 克隆项目并安装依赖

```powershell
git clone https://github.com/zzm1234560621-prog/skydive-ds.git
cd skydive-ds

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. （推荐）下载 0.1s 离线语音模型（SenseVoiceSmall ONNX）

如需开启本地离线语音控制（完全免费、无需云端 STT），运行以下脚本将 239MB 量化模型下载到 `.models/sense-voice-int8/`：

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

- 复制 `config.example.json` 为 `config.json` 并填入你的 `api_key`，**或者**启动程序后直接点击顶部悬浮胶囊右上角的 **「设置」** 填写并点击 **「测试连接 & 测速」**。
- `config.json` 已被 `.gitignore` 忽略，不会被上传到仓库。

### 4. 启动 Skydive-DS

- **推荐以管理员权限启动**（确保在 Windows UIPI 保护下可正常操作 Edge / Chrome / 系统窗口）：
  - 双击 `start_admin.bat`
- **普通权限启动**：
  - 双击 `start.bat` 或运行 `.\.venv\Scripts\python.exe -m skydive_ds.main`

### 5. 常用快捷键与交互
- **`Alt + Space`**：随时呼出 / 隐藏顶部悬浮胶囊
- **点击 `🎤 语音`**：开启实时语音监听（说完停顿 1 秒自动执行，中途可随时插话）
- **移动鼠标 / 双击 `Esc`**：瞬间接管控制权并急停
- **点击 `▶ 继续` / `+ 新任务` / `✕`**：无缝续跑、清空新任务、彻底退出程序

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
│   ├── main.py          # 应用入口、DPI 感知、系统托盘与全局热键
│   ├── agent.py         # 核心编排器（并行抓屏+UIA、剪贴板验货闸门、动态推理、防死循环）
│   ├── capture.py       # 高速抓屏、原生像素刻度尺、事件驱动帧差收敛
│   ├── uia.py           # Windows UIA 前台控件与任务栏图标精确坐标提取
│   ├── executor.py      # Win32 SendInput 贝塞尔滑行鼠标、滚轮、Unicode 流式打字与接管守卫
│   ├── dsl.py           # 超紧凑流式 DSL 协议与系统提示词
│   ├── planner.py       # 模型自主任务拆解与中途动态重排
│   ├── memory.py        # 4 层上下文记忆、意图分类与滚动压缩
│   ├── llm_client.py    # 持久连接流式多模态客户端（DeepSeek / OpenCode / Custom）
│   ├── voice.py         # SenseVoiceSmall (0.1s) / Whisper 离线 STT、自适应滞后 VAD 与防幻觉过滤
│   ├── overlay.py       # PyQt6 全屏透明光效 Overlay、悬浮胶囊、左下 HUD 与设置面板
│   ├── hardware.py      # 硬件检测与 Cloud / iGPU / NVIDIA 档位适配
│   ├── cache.py         # 本地技能指纹缓存
│   └── config.py        # 配置数据模型与读写
├── tests/               # 完整单元测试（DSL、内存、规划、剪贴板验货、语音 VAD 等）
├── start_admin.bat      # 管理员权限无黑窗一键启动
├── start.bat            # 普通权限一键启动
├── config.example.json  # 配置模板（不含密钥）
└── requirements.txt
```

---

## 🔒 安全与隐私

- 本项目完全在你的本地 Windows 电脑运行，仅在执行视觉决策时将压缩后的当前屏幕画面发送至你自行配置的模型 API。
- 涉及登录、支付、删除等敏感操作时，AI 会暂停并等待人类接管；你可以随时通过移动鼠标或双击 `Esc` 强制中止。

## 📄 License

本项目基于 [MIT License](LICENSE) 开源。
