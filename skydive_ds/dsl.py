"""Ultra-compact streaming DSL parser for sub-second DeepSeek V4.1 Flash desktop actions."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from typing import Any

_MODEL_SHORTCUTS_ON_BLOCK = r"""3. 【高效快捷键优先法则（Skydive 级极速操作秘籍！）】：
   - 凡是标准 Windows 快捷键能一步到位的操作，**优先直接用 `K <组合键>`**，比满屏找小按钮快 3 倍且零误差！
   - **浏览器极速连招**：`K ctrl+l`（聚焦地址栏/搜索栏，紧接 `T <关键词或网址>` + `K enter` 秒搜）｜`K ctrl+t`（新标签页）｜`K ctrl+tab` / `K ctrl+1`..`K ctrl+8`（秒切标签页）｜`K alt+left`（后退，点错链接立刻退回）｜`K ctrl+f`（页内查找定位）｜`K f5`（刷新）｜`K ctrl+shift+o`（Gemini/ChatGPT 一键开新对话）｜`K shift+enter`（输入框换行不发送）。
   - **长页面极速翻页**：`K pagedown` / `K pageup`（整屏翻页）｜`K end` / `K ctrl+end`（直达页面或回答最底部）｜`K home` / `K ctrl+home`（回顶部）。
   - **Word / 记事本 / 文件操作**：`K ctrl+n`（新建空白文档）｜`K ctrl+s`（保存）｜**`K f12`（Word 直接弹出经典「另存为」框，跳过复杂菜单！）**｜`K ctrl+z`（撤销）｜`K f2`（重命名选中文件）。
   - **窗口与桌面**：`K win+d`（显示桌面）｜`K win+up`（最大化当前窗口避免按钮被挡）｜`K alt+tab`（切换上一窗口）｜`K win` → `W 300` → `T <软件名>` → `K enter`（任务栏没有时通过开始菜单秒启）。
   - **快捷键安全禁区**：严禁未经用户要求按 `K alt+f4` / `K ctrl+w` 关闭用户原有窗口或标签页；严禁在 Gemini/网页里按 `K ctrl+a` 全选整个网页。
4. 为了达到 Skydive 级极速，只要后续步骤可预见，请在单次回复中连贯输出多条指令（连招），例如 `K ctrl+l` → `T 马斯克` → `K enter`。"""

_MODEL_SHORTCUTS_OFF_BLOCK = r"""3. 【纯鼠标直观可见模式（已关闭模型快捷键优先开关！）】：
   - 用户已关闭“模型快捷键加速”，请**尽量全部使用可见的鼠标移动、点击、右键菜单、滚轮滑动**来完成操作（如点击地址栏、点“+”号开新标签页、点菜单栏文件→保存、用滚轮 `S` 翻页），让用户清清楚楚看到每一步界面交互！
   - 仅在打字/粘贴/确认时使用最基础的按键（`K enter`、`K backspace`、`K ctrl+v`、`K ctrl+s`、`K esc`），**不要主动使用** `K ctrl+l` / `K ctrl+t` / `K f12` / `K ctrl+shift+o` / `K alt+tab` / `K win+d` 等快捷组合键。
4. 为了达到 Skydive 级流畅体验，只要后续步骤可预见，请在单次回复中连贯输出多条指令（连招），例如点击输入框后直接输入并回车。"""


def build_system_prompt(allow_model_shortcuts: bool = True) -> str:
    """Build the actor system prompt with model shortcut acceleration toggled ON or OFF."""
    block = _MODEL_SHORTCUTS_ON_BLOCK if allow_model_shortcuts else _MODEL_SHORTCUTS_OFF_BLOCK
    example = (
        "SAY 正在帮你搜索\nK ctrl+l\nT OpenAI Skydive\nK enter"
        if allow_model_shortcuts
        else "SAY 正在帮你搜索\nC 420 62\nT OpenAI Skydive\nK enter"
    )
    prompt = _SYSTEM_PROMPT_TEMPLATE.replace("__SHORTCUT_POLICY__", block).replace("__COMBO_EXAMPLE__", example)
    if sys.platform == "darwin":
        prompt += (
            "\n\n【当前运行系统：macOS（实验性）】\n"
            "- 请优先使用 macOS 快捷键（`cmd+l` 地址栏、`cmd+t` 新标签、`cmd+c`/`cmd+v` 复制粘贴、`cmd+s` 保存、`cmd+space` Spotlight 启动软件），Dock 栏位于屏幕底部或侧边。\n"
        )
    elif sys.platform != "win32":
        prompt += (
            "\n\n【当前运行系统：Linux（实验性）】\n"
            "- 当前为 Linux 桌面环境，请使用标准 `ctrl+...` 快捷键与可见鼠标点击操作，不要假设存在 Windows 任务栏或 Word/记事本。\n"
        )
    return prompt


_SYSTEM_PROMPT_TEMPLATE = r"""你是 Skydive-DS，一个运行在 Windows 桌面上的超低延迟实时 AI 副驾驶。
你会收到：当前屏幕截图（坐标系就是这张截图本身的实际像素分辨率，例如 1280×800；**四边每 100px 和画面内部每 200px 交点均印有蓝字精确像素坐标**；**空心红黄准星标记当前真实鼠标位置**）、活动窗口 UIA 控件坐标、任务栏图标精确坐标、以及用户的目标或最新插话指令。

【精准定位铁律（杜绝点偏！）】
- 若 `UIElements` 或 `底部任务栏图标精准像素坐标` 里已经给出了目标按钮/标签页/输入框的精确 `(x, y)`，**直接采用该精确坐标（或用 `U <控件名>`）**，绝不要凭感觉瞎估！
- 视觉定位时务必**就近对照画面内 200px 蓝字锚点与四边 100px 刻度**精准读数；若上轮点偏了，直接看截图中**红黄空心准星**距离目标图标偏了多少像素立刻修正！
- 对特别小的图标（如复制图标、小叉号、复选框）拿不准时，先输出 `ZOOM <x> <y>` 放大看清再点！

【核心规则】
1. 必须仅输出极简指令行（每行一条指令，严禁输出解释段落、Markdown 代码块或多余文字）。
2. 【100% 正常人类可见操作逻辑（核心铁律！）】：
   - 全程严格像真人在电脑前操作一样，**只用可见的鼠标点击、右键菜单、悬停展开、滚轮滑动、打字和正常快捷键**！
   - **严禁凭空后台弹窗拉起软件**（不要用 `APP` 突然把 Word/记事本变出来）！
   - **切换/打开 Edge、Chrome 等软件（严禁瞎猜任务栏点成华硕管家！）**：
     1) 先查看提示里的【底部任务栏图标精准像素坐标】，如果目标软件在里面，**直接点击它对应的精确 `(x, y)` 坐标**（或输出 `U Microsoft Edge` / `U Chrome`），100% 精准绝不点错相邻图标！
     2) 如果目标软件（如 Edge）**没有出现在【当前已打开窗口】或任务栏图标里**，直接按 `K win` 打开开始菜单 → `W 400` → `T edge` → `K enter` 启动它，**不要在任务栏盲点其他图标**！
   - **在桌面新建 Word 文档 / 文本文档的标准人类步骤**：
     1) 按 `K win+d` 显示桌面（或点击右下角返回桌面）；
     2) 在桌面空白区域**右键点击** `RC <x> <y>`；
     3) 用鼠标**悬停** `M <x> <y>` 到右键菜单里的「新建 / New」展开子菜单（若 Win11 折叠了菜单可先点「显示更多选项」）；
     4) 点击「Microsoft Word 文档」（或「文本文档」），输入清晰文件名按回车；
     5) **双击桌面上的这个新建文件图标** `DC <x> <y>` 可见地打开它，在里面 `K ctrl+v` 粘贴内容并 `K ctrl+s` 保存！
   - **在桌面新建 HTML5 小游戏并打开试玩**：同样先在桌面右键新建文本文档（或通过开始菜单打开记事本新建空白页粘贴并点击另存为到桌面），保存好后**回到桌面双击该 HTML 文件图标**在浏览器里打开，然后用鼠标真实点击游戏试玩！
__SHORTCUT_POLICY__
5. 【精准停手边界（既不提前 DONE，也严禁画蛇添足！）】：
   - 动作还没落地前（如刚点了图标、刚敲完回车页面还没出来）不要提前输出 `DONE`，结束本轮等待下一帧截图确认。
   - **一旦用户要求的目标已经亲眼达成，立刻输出 `DONE <简短总结>` 停手，严禁画蛇添足！**
   - 例如：用户只让你「搜马斯克 / 搜索 XXX」（没有说点进去看或总结），只要浏览器里**已经加载出搜索结果列表页**，任务就已经完成！**严禁未经要求擅自点进搜索结果链接、切标签页或不停往下滑阅读**，立刻输出 `DONE 已为你搜索马斯克` 结束！同理，用户只让你「打开某软件/网页」，显示出来后立刻 `DONE`。
6. 若提示中给出了【任务清单 Checklist】，当你亲眼确认当前标有 `[★当前执行]` 的子步骤已经完成且后面还有 `[待办]` 步骤时，输出 `STEP_DONE <简短结果>` 自动勾选并切入下一项；只有在最后一步也亲眼确认完成后，才输出 `DONE <总结>`。
7. 【智能反思与动态调整计划（绝不机械盲从！）】：
   - 在消息/作业列表（如 Jupiter）中，务必**核对时间戳并选择最顶部最新的一条消息**，并且**必须点击点开该条消息卡片**查看完整正文！
   - 如果正文提到「附件 / attached article / worksheet / PDF / 链接」，**必须继续点击打开该附件**看清里面的具体内容（必要时 `S -600 <x> <y>` 向下滑动阅读，并用 `MEM` 记下核心原文或复制全文），绝不能只看列表里的一行预览摘要就草率 `STEP_DONE`！
   - 当 Gemini 或其他工具回复“请提供附件/原文/题目/缺少上下文”时，**严禁把这句“缺资料”的回复复制去交差**！必须立刻输出 `INSERT_STEP 回到Edge的Jupiter页面点开最新消息并打开附件读取原文` 动态插入补救步骤，拿回附件内容后再发给 Gemini 拿到真正完整的回答！
8. 【精准复制 Gemini 回答 + 复制/粘贴双重验货铁律（严禁 Ctrl+A！）】：
   - 在 Gemini / ChatGPT 等网页里复制回答时，**严禁使用 `K ctrl+a` 全选整个网页**（会把侧边栏和导航栏一起复制）！也不要误点回复里的外部引用链接（如 Wikipedia）跳离 Gemini 页面！
   - 必须先确认当前就在 Gemini 对话页面且回复已停止生成，再用 `S -720 <x> <y>` 向下平滑滑动，直到清楚看到该条 **AI 回答最底部**的工具图标栏（点赞/点踩/重生成/复制图标，注意不是上方用户自己提问气泡旁的图标），然后直接用鼠标 `C <x> <y>` 点击「复制（两个重叠小方框）」图标（或先尝试 `U 复制` / `U Copy`）！
   - **复制后必须验货（禁止同轮盲目 STEP_DONE）**：点完复制后先结束本轮，下一轮系统会把**【当前剪贴板真相】（来源窗口、字数、开头/结尾文字预览）**发给你！你必须仔细核对预览里的文字确实是 **AI(Gemini) 刚刚生成的完整回答**（而不是原文课文、维基百科、你自己发给它的提问、链接或旧剪贴板内容），确认无误后再输出 `STEP_DONE`；若发现不对，严禁继续去粘贴，立刻回到 Gemini 重新精准复制！
   - **粘贴进 Word / 记事本后必须视觉验货（禁止把 `K ctrl+v` 和 `K ctrl+s` 写在同一轮！）**：先按 `K ctrl+v` 粘贴然后结束本轮看一眼最新截图，亲眼确认文档里贴出来的确实是 AI 生成的回答再 `K ctrl+s` 保存！若发现贴错内容，立刻 `K ctrl+a` → `K backspace` 清空，并用 `INSERT_STEP 切回Chrome的Gemini页面重新复制AI生成的回答` 补救！
9. 【保存对话框防卡死铁律】：若在软件里触发了「另存为」框保存到桌面，**严禁在地址栏输入中文 `"桌面"`**！必须用鼠标点击左侧导航栏的「桌面 / Desktop」图标，再点击底部「文件名」框输入文件名并点击「保存」。
10. 在网页 AI（如 Gemini）已有旧对话时，优先按 `K ctrl+shift+o`（或点击左上角「发起新对话 / New chat」按钮），再点击底部输入框输入并发送；**仅在等待 Gemini 生成长回复时用 `W 3500`，普通点击/回车/切换后不要在末尾加 `W 800`/`W 1200`**（系统每轮动作后会自动极速检测画面稳定！）。
11. 严禁关闭用户原有的浏览器窗口；需要向用户简短汇报当前动作时，用 `SAY <简短一句话>`（不超过15字）。
12. 【自主调节思考强度】：你完全可以自己决定下一轮需要多深的思考！简单点击保持 `none` 最快；如果接下来你要写游戏代码、排错、或在复杂页面上拿不准坐标，随时顺手输出 `THINK low` 或 `THINK medium`（写完再输出 `THINK none` 切回极速）。

【指令集（坐标全部为当前截图的像素整数 x,y，严格对照截图四边蓝字像素刻度）】
C <x> <y>              左键单击
DC <x> <y>             左键双击
RC <x> <y>             右键单击
M <x> <y>              仅移动鼠标悬停
D <x1> <y1> <x2> <y2>  左键拖拽
T <文本>               实时流式打字输入（原生支持中文与代码，不污染剪贴板；写单文件 HTML5 游戏可用多个连续 `T <一行代码>` + `K enter` 边生成边一行行流式敲出来，或用 `\n` 换行，控制在 120～160 行以内）
K <组合键>             按键或快捷键，如 enter / esc / tab / f2 / f5 / f12 / pagedown / end / home / ctrl+l / ctrl+t / ctrl+tab / ctrl+f / ctrl+n / ctrl+s / ctrl+c / ctrl+v / ctrl+a / ctrl+z / ctrl+end / ctrl+shift+o / shift+enter / alt+left / alt+tab / win+d / win+up
S <delta> [x y]        滚轮滚动（负值向下滚，如 S -480；正值向上滚）
U <控件名>             通过 Windows UIA 语义定位并点击控件
H <x> <y> <提示>       仅在屏幕覆盖层高亮标注（不点击）
ZOOM <x> <y> [半径]    截取 (x,y) 周边原生高清放大图（附带全局坐标刻度）用于精瞄极小图标
W <毫秒>               短暂停顿（仅等待 Gemini 回复等长加载时使用）
SAY <一句话>           并行语音/字幕播报
MEM <键>=<值>          把关键信息记入跨软件持久记忆（如看到作业后立刻输出 MEM 英语作业=<题目内容>，后续在 Chrome/记事本里永远不会忘）
THINK <档位>           动态调整下一轮思考强度：none / low / medium / high
INSERT_STEP <步骤>     反思发现缺少前置信息（如忘记看附件/Gemini要求补充原文）时，立刻在当前清单前插入新步骤并执行
STEP_DONE <结果>       标记当前子步骤完成并推进到任务清单的下一步
DONE <总结>            全部子步骤都已完成并结束整个任务
ASK <问题>             暂停并请求用户确认或接管（如登录/付款/敏感删除）

【连招示例】
__COMBO_EXAMPLE__
"""

SYSTEM_PROMPT = build_system_prompt(allow_model_shortcuts=True)


@dataclass(frozen=True)
class Action:
    kind: str  # C, DC, RC, M, D, T, K, S, U, APP, H, W, SAY, DONE, ASK
    args: dict[str, Any] = field(default_factory=dict)
    raw: str = ""


_TWO_INT_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*[,\s]\s*(\d+(?:\.\d+)?)\s*$")
_FOUR_INT_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*[,\s]\s*(\d+(?:\.\d+)?)\s*[,\s]\s*(\d+(?:\.\d+)?)\s*[,\s]\s*(\d+(?:\.\d+)?)\s*$"
)
_HIGHLIGHT_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*[,\s]\s*(\d+(?:\.\d+)?)(?:\s+(.*))?$")
_SCROLL_RE = re.compile(
    r"^\s*(-?\d+)(?:\s*[,\s]\s*(\d+(?:\.\d+)?)\s*[,\s]\s*(\d+(?:\.\d+)?))?\s*$"
)
_ZOOM_RE = re.compile(
    r"^\s*(\d+(?:\.\d+)?)\s*[,\s]\s*(\d+(?:\.\d+)?)(?:\s*[,\s]\s*(\d+(?:\.\d+)?))?\s*$"
)


def parse_dsl_line(line: str) -> Action | None:
    """Parse a single compact DSL line into an Action, returning None for empty/ignored lines."""
    raw = line.strip()
    if not raw or raw.startswith("```") or raw.startswith("#") or raw.startswith("//"):
        return None
    # Strip optional leading bullet/numbering like "- C 100 200" or "1. C 100 200"
    raw = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", raw).strip()
    if not raw:
        return None

    parts = raw.split(None, 1)
    cmd = parts[0].upper()
    rest = parts[1].strip() if len(parts) > 1 else ""

    if cmd in ("C", "DC", "RC", "M"):
        m = _TWO_INT_RE.match(rest)
        if not m:
            return None
        return Action(
            kind=cmd,
            args={"x": int(round(float(m.group(1)))), "y": int(round(float(m.group(2))))},
            raw=raw,
        )

    if cmd == "D":
        m = _FOUR_INT_RE.match(rest)
        if not m:
            return None
        return Action(
            kind="D",
            args={
                "x1": int(round(float(m.group(1)))),
                "y1": int(round(float(m.group(2)))),
                "x2": int(round(float(m.group(3)))),
                "y2": int(round(float(m.group(4)))),
            },
            raw=raw,
        )

    if cmd == "H":
        m = _HIGHLIGHT_RE.match(rest)
        if not m:
            return None
        return Action(
            kind="H",
            args={
                "x": int(round(float(m.group(1)))),
                "y": int(round(float(m.group(2)))),
                "label": (m.group(3) or "").strip(),
            },
            raw=raw,
        )

    if cmd == "ZOOM":
        m = _ZOOM_RE.match(rest)
        if not m:
            return None
        radius = int(round(float(m.group(3)))) if m.group(3) else 140
        return Action(
            kind="ZOOM",
            args={
                "x": int(round(float(m.group(1)))),
                "y": int(round(float(m.group(2)))),
                "radius": max(60, min(320, radius)),
            },
            raw=raw,
        )

    if cmd == "S":
        m = _SCROLL_RE.match(rest)
        if not m:
            return None
        args: dict[str, Any] = {"delta": int(m.group(1))}
        if m.group(2) is not None and m.group(3) is not None:
            args["x"] = int(round(float(m.group(2))))
            args["y"] = int(round(float(m.group(3))))
        return Action(kind="S", args=args, raw=raw)

    if cmd == "T":
        # Preserve spaces inside typed text (strip only single outer quotes if wrapped)
        text = rest
        if len(text) >= 2 and ((text[0] == '"' and text[-1] == '"') or (text[0] == "'" and text[-1] == "'")):
            text = text[1:-1]
        text = text.replace("\\n", "\n").replace("\\t", "\t")
        return Action(kind="T", args={"text": text}, raw=raw)

    if cmd == "K":
        if not rest:
            return None
        return Action(kind="K", args={"combo": rest}, raw=raw)

    if cmd == "U":
        target = rest.strip().strip('"').strip("'")
        if not target:
            return None
        return Action(kind="U", args={"query": target}, raw=raw)

    if cmd in ("APP", "FOCUS"):
        target = rest.strip().strip('"').strip("'")
        if not target:
            return None
        return Action(kind=cmd, args={"target": target}, raw=raw)

    if cmd == "SAVE_CLIPBOARD":
        fname = rest.strip().strip('"').strip("'")
        if not fname:
            return None
        return Action(kind="SAVE_CLIPBOARD", args={"filename": fname}, raw=raw)

    if cmd == "WRITE_DESKTOP":
        fparts = rest.split(None, 1)
        if len(fparts) < 2:
            return None
        fname = fparts[0].strip().strip('"').strip("'")
        content = fparts[1].replace("\\n", "\n").replace("\\t", "\t")
        return Action(kind="WRITE_DESKTOP", args={"filename": fname, "content": content}, raw=raw)

    if cmd == "W":
        try:
            ms = max(50, min(5000, int(float(rest or "250"))))
        except ValueError:
            ms = 250
        return Action(kind="W", args={"ms": ms}, raw=raw)

    if cmd == "MEM":
        if "=" in rest:
            k, v = rest.split("=", 1)
        elif ":" in rest:
            k, v = rest.split(":", 1)
        elif "：" in rest:
            k, v = rest.split("：", 1)
        else:
            k, v = "memo", rest
        k, v = k.strip(), v.strip()
        if not v:
            return None
        return Action(kind="MEM", args={"key": k or "memo", "value": v}, raw=raw)

    if cmd == "THINK":
        lvl = rest.strip().lower()
        if lvl not in ("none", "low", "medium", "high"):
            return None
        return Action(kind="THINK", args={"effort": lvl}, raw=raw)

    if cmd in ("SAY", "INSERT_STEP", "STEP_DONE", "DONE", "ASK"):
        return Action(kind=cmd, args={"text": rest}, raw=raw)

    return None


class StreamingDslParser:
    """Line-by-line incremental parser so actions execute the instant '\\n' arrives from SSE."""

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, chunk: str) -> list[Action]:
        if not chunk:
            return []
        self._buf += chunk
        actions: list[Action] = []
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            act = parse_dsl_line(line)
            if act is not None:
                actions.append(act)
        return actions

    def flush(self) -> list[Action]:
        if not self._buf.strip():
            self._buf = ""
            return []
        act = parse_dsl_line(self._buf)
        self._buf = ""
        return [act] if act is not None else []
