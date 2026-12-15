"""Unit tests for the 0ms local workflow skill cache."""

from pathlib import Path

from skydive_ds.cache import SkillCache


def test_skill_cache_record_lookup_and_invalidate(tmp_path: Path):
    cache_file = tmp_path / "cache.json"
    cache = SkillCache(path=cache_file)

    assert cache.lookup("打开设置", "fp123") is None

    cache.record("打开设置。", "fp123", ["SAY 好的", "C 120 80", "K enter", "DONE 完成"])
    # Reload from disk to verify persistence
    reloaded = SkillCache(path=cache_file)
    hit = reloaded.lookup("  打开设置  ", "fp123")
    assert hit == ["C 120 80", "K enter"]

    # First failure keeps entry, second failure invalidates
    reloaded.mark_failure("打开设置", "fp123")
    assert reloaded.lookup("打开设置", "fp123") == ["C 120 80", "K enter"]
    reloaded.mark_failure("打开设置", "fp123")
    assert reloaded.lookup("打开设置", "fp123") is None
