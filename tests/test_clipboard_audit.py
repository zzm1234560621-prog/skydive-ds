"""Unit tests for clipboard truth auditing and copy-step STEP_DONE verification gate."""

from skydive_ds.agent import audit_clipboard_state, format_clipboard_preview, is_copy_like_step


def test_copy_step_detection_and_preview():
    assert is_copy_like_step("等Gemini生成完滑到底部点复制按钮复制回答") is True
    assert is_copy_like_step("Copy Gemini answer") is True
    assert is_copy_like_step("打开Word新建文档并保存") is False

    assert format_clipboard_preview("") == "(空)"
    long_text = "A" * 200 + "MIDDLE" + "B" * 120
    prev = format_clipboard_preview(long_text, head=20, tail=10)
    assert prev.startswith("A" * 20)
    assert prev.endswith("B" * 10)
    assert " ... " in prev


def test_blocks_step_done_when_clipboard_unchanged_on_copy_step():
    audit = audit_clipboard_state(
        before_text="Old unrelated clipboard content from earlier",
        after_text="Old unrelated clipboard content from earlier",
        current_step_title="等Gemini生成完滑到底部点复制按钮复制回答",
        active_window="chrome.exe · Google Gemini",
        step_clipboard_updated=False,
        step_clipboard_shown=False,
    )
    assert audit.changed is False
    assert audit.block_step_done is True
    assert any("完全未变化" in r for r in audit.suspicious_reasons)


def test_holds_one_turn_for_verification_when_copy_and_step_done_in_same_turn():
    ai_reply = (
        "Here is a complete summary and study guide for 'The Third Wave' by Ron Jones, "
        "covering key themes of conformity, groupthink, and likely quiz questions."
    )
    # Turn 1: model clicked copy and tried STEP_DONE in same turn -> hold 1 turn so model sees preview
    audit_t1 = audit_clipboard_state(
        before_text="old text",
        after_text=ai_reply,
        current_step_title="等Gemini生成完滑到底部点复制按钮复制回答",
        active_window="chrome.exe · The Third Wave Summary",
        step_clipboard_updated=False,
        step_clipboard_shown=False,
    )
    assert audit_t1.changed is True
    assert audit_t1.suspicious_reasons == ()
    assert audit_t1.block_step_done is True

    # Turn 2: model has now seen the preview in prompt and confirms STEP_DONE -> allowed!
    audit_t2 = audit_clipboard_state(
        before_text=ai_reply,
        after_text=ai_reply,
        current_step_title="等Gemini生成完滑到底部点复制按钮复制回答",
        active_window="chrome.exe · The Third Wave Summary",
        clipboard_source_window="chrome.exe · The Third Wave Summary",
        step_clipboard_updated=True,
        step_clipboard_shown=True,
    )
    assert audit_t2.changed is False
    assert audit_t2.suspicious_reasons == ()
    assert audit_t2.block_step_done is False


def test_catches_copied_own_prompt():
    prompt_sent = "请帮我总结一下CommonLit里的The Third Wave这篇文章并预测明天英语小测的重点题目"
    audit = audit_clipboard_state(
        before_text="",
        after_text=prompt_sent,
        current_step_title="等Gemini生成完滑到底部点复制按钮复制回答",
        active_window="chrome.exe · Google Gemini",
        recent_typed_texts=[prompt_sent],
        step_clipboard_updated=False,
        step_clipboard_shown=False,
    )
    assert audit.block_step_done is True
    assert any("用户提问" in r for r in audit.suspicious_reasons)


def test_catches_non_ai_source_window_like_wikipedia_or_commonlit():
    wiki_text = (
        "The Third Wave was an experimental social movement created by California high school "
        "history teacher Ron Jones in 1967 to explain how the German population could accept the Nazi regime."
    )
    audit = audit_clipboard_state(
        before_text="",
        after_text=wiki_text,
        current_step_title="等Gemini生成完滑到底部点复制按钮复制回答",
        active_window="chrome.exe · The Third Wave (experiment) - Wikipedia",
        step_clipboard_updated=False,
        step_clipboard_shown=False,
    )
    assert audit.block_step_done is True
    assert any("不像 AI(Gemini) 回答页面" in r for r in audit.suspicious_reasons)


def test_catches_url_only_and_missing_attachment_refusal():
    audit_url = audit_clipboard_state(
        before_text="",
        after_text="https://en.wikipedia.org/wiki/The_Third_Wave_(experiment)",
        current_step_title="等Gemini生成完滑到底部点复制按钮复制回答",
        active_window="chrome.exe · Google Gemini",
    )
    assert audit_url.block_step_done is True
    assert any("网址链接" in r for r in audit_url.suspicious_reasons)

    audit_refusal = audit_clipboard_state(
        before_text="",
        after_text="I cannot see the attached file. Please paste the text of the article so I can help.",
        current_step_title="等Gemini生成完滑到底部点复制按钮复制回答",
        active_window="chrome.exe · Google Gemini",
    )
    assert audit_refusal.block_step_done is True
    assert any("缺少附件" in r for r in audit_refusal.suspicious_reasons)


def test_non_copy_step_never_blocks_and_escape_valve_prevents_deadlock():
    non_copy = audit_clipboard_state(
        before_text="same",
        after_text="same",
        current_step_title="打开Word新建文档粘贴回答并保存到桌面",
        active_window="winword.exe · 文档1",
    )
    assert non_copy.is_copy_step is False
    assert non_copy.block_step_done is False

    # If user already had valid AI text in clipboard before step and model explicitly confirmed after 2 blocks
    existing_ai = "Here is a comprehensive study guide and summary of The Third Wave experiment for your quiz."
    escape = audit_clipboard_state(
        before_text=existing_ai,
        after_text=existing_ai,
        current_step_title="复制Gemini回答",
        active_window="chrome.exe · Google Gemini",
        clipboard_source_window="chrome.exe · Google Gemini",
        step_clipboard_updated=False,
        step_clipboard_shown=True,
        block_count=2,
    )
    assert escape.block_step_done is False
