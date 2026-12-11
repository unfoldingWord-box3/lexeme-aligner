"""door43_language: ISO 639-3 -> Door43 code, with dataset/door43_langname_overrides.json applied."""
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "pipeline/scripts/tools"))

needs_data = pytest.mark.skipif(not (REPO / "dataset/door43_langnames.json").exists()
                                or not (REPO / "dataset/iso-639-3.tab").exists(),
                                reason="dataset/door43_langnames.json or iso-639-3.tab not present")


@needs_data
def test_burmese_name_is_unicode_not_zawgyi():
    from usj_to_aligned_usfm import door43_language
    code, entry = door43_language("mya")
    assert code == "my"
    assert entry["ln"] == "မြန်မာစာ"  # မြန်မာစာ
    assert "္" not in entry["ln"]  # Zawgyi writes asat as the virama


@needs_data
def test_language_without_override_unchanged():
    from usj_to_aligned_usfm import door43_language
    code, entry = door43_language("hau")
    assert code == "ha" and entry["lc"] == "ha"
