"""Unit tests for the compact streaming DSL parser."""

from skydive_ds.dsl import StreamingDslParser, parse_dsl_line


def test_parse_single_commands():
    assert parse_dsl_line("C 542 318").args == {"x": 542, "y": 318}
    assert parse_dsl_line("DC 100, 200").kind == "DC"
    assert parse_dsl_line("RC 88 99").kind == "RC"
    assert parse_dsl_line("D 10 20 300 400").args == {"x1": 10, "y1": 20, "x2": 300, "y2": 400}
    assert parse_dsl_line("T 你好世界 Skydive").args == {"text": "你好世界 Skydive"}
    assert parse_dsl_line('T "quoted text"').args == {"text": "quoted text"}
    assert parse_dsl_line("K ctrl+shift+s").args == {"combo": "ctrl+shift+s"}
    assert parse_dsl_line("S -480 500 500").args == {"delta": -480, "x": 500, "y": 500}
    assert parse_dsl_line('U "发送"').args == {"query": "发送"}
    assert parse_dsl_line("APP notepad").args == {"target": "notepad"}
    assert parse_dsl_line("FOCUS edge").args == {"target": "edge"}
    assert parse_dsl_line("SAVE_CLIPBOARD 英语作业_Gemini.txt").args == {
        "filename": "英语作业_Gemini.txt"
    }
    wd = parse_dsl_line("WRITE_DESKTOP game.html <h1>Hi</h1>\\n<p>Play</p>")
    assert wd is not None and wd.kind == "WRITE_DESKTOP"
    assert wd.args["filename"] == "game.html"
    assert wd.args["content"] == "<h1>Hi</h1>\n<p>Play</p>"
    assert parse_dsl_line("H 500 200 点这个按钮").args == {
        "x": 500,
        "y": 200,
        "label": "点这个按钮",
    }
    assert parse_dsl_line("SAY 正在打开记事本").args == {"text": "正在打开记事本"}
    assert parse_dsl_line("DONE 全部完成").args == {"text": "全部完成"}
    assert parse_dsl_line("ASK 确认付款吗？").args == {"text": "确认付款吗？"}


def test_ignore_markdown_and_strip_bullets():
    assert parse_dsl_line("```text") is None
    assert parse_dsl_line("```") is None
    assert parse_dsl_line("# comment") is None
    act = parse_dsl_line("1. C 120 340")
    assert act is not None and act.kind == "C" and act.args == {"x": 120, "y": 340}
    act2 = parse_dsl_line("- K enter")
    assert act2 is not None and act2.kind == "K" and act2.args == {"combo": "enter"}


def test_streaming_chunked_feed():
    parser = StreamingDslParser()
    assert parser.feed("SAY 正在") == []
    out1 = parser.feed("搜索\nC 420 ")
    assert len(out1) == 1 and out1[0].kind == "SAY" and out1[0].args["text"] == "正在搜索"

    out2 = parser.feed("62\nK ctrl+a\nT Deep")
    assert [a.kind for a in out2] == ["C", "K"]

    out3 = parser.feed("Seek\nK enter")
    assert [a.kind for a in out3] == ["T"]

    flushed = parser.flush()
    assert [a.kind for a in flushed] == ["K"] and flushed[0].args["combo"] == "enter"
