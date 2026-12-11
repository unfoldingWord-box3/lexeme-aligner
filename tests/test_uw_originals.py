"""Offline tests for uw_originals.py: MACULA words -> UGNT/UHB words (plans/aligned-usj-to-verseobjects.md, step 2).
Small hand-written USFM and spine rows; no spine DB, no downloads."""
import sqlite3

import lexeme_aligner.uw_originals as U

UGNT = r"""\id TIT
\c 1
\v 1 \w Παῦλος|lemma="Παῦλος" strong="G39720" x-morph="Gr,N,,,,,NMS,"\w*, \w δοῦλος|lemma="δοῦλος" strong="G14010" x-morph="Gr,N,,,,,NMS,"\w* \w Θεοῦ|lemma="θεός" strong="G23160" x-morph="Gr,N,,,,,GMS,"\w* \w καὶ|lemma="καί" strong="G25320" x-morph="Gr,CC,,,,,,,,"\w* \w Θεοῦ|lemma="θεός" strong="G23160" x-morph="Gr,N,,,,,GMS,"\w*
\v 2 \w μήποτε|lemma="μήποτε" strong="G33790" x-morph="Gr,CS,,,,,,,,"\w* \w δεῖ|lemma="δεῖ" strong="G12100" x-morph="Gr,V,IPA3,,S,"\w*
"""

UHB = r"""\id RUT
\c 1
\d \w לְ⁠דָוִ֑ד|lemma="דָּוִד" strong="l:H1732" x-morph="He,R:Np"\w*
\v 1 \w וַ⁠יֵּ֨לֶךְ|lemma="יָלַךְ" strong="c:H3212" x-morph="He,C:Vqw3ms"\w* \w וְ⁠אִשְׁתּ֖⁠וֹ|lemma="אִשָּׁה" strong="c:H0802" x-morph="He,C:Ncfsc:Sp3ms"\w*\f + \ft Q \+w קְרִי|lemma="x" strong="H9999" x-morph="He,Ncmsa"\+w*\f*
\v 2 \w כְּנָפָֽי⁠ו|lemma="כָּנָף" strong="H3671" x-morph="He,D"\w*
"""


def sp(key, surface, lexeme, lemma=""):
    return {"key": key, "surface": surface, "lexeme": lexeme, "lemma": lemma}


def test_parse_book_counts_occurrences_and_skips_footnotes():
    g = U.parse_book(UGNT)
    v1 = g[(1, 1)]
    assert [w.text for w in v1] == ["Παῦλος", "δοῦλος", "Θεοῦ", "καὶ", "Θεοῦ"]
    assert (v1[2].occurrence, v1[2].occurrences, v1[4].occurrence) == (1, 2, 2)
    h = U.parse_book(UHB)
    assert [w.strong for w in h[(1, 1)]] == ["c:H3212", "c:H0802"]   # the qere footnote word is not there
    assert h[(1, 0)][0].text == "לְ⁠דָוִ֑ד"                          # Psalm-style title before \v 1 = verse 0


def test_uhb_suffix_part_has_no_strong_and_odd_words_are_listed():
    h = U.parse_book(UHB)
    us, odd = U.units(h[(1, 1)], hebrew=True)
    assert [(u.surface, u.strong, u.morph) for u in us[2:]] == [
        ("וְ", "c", "C"), ("אִשְׁתּ֖", "H0802", "Ncfsc"), ("וֹ", None, "Sp3ms")]
    assert odd == []
    _, odd = U.units(h[(1, 2)], hebrew=True)
    assert [w.morph for w in odd] == ["He,D"]       # two text parts, one morph part: a UHB data error


def test_strong_num_conventions():
    assert U.strong_num("G39720") == 3972
    assert U.strong_num("H1121a") == 1121
    assert U.strong_num("2050b") == 2050
    assert U.strong_num("b") is None and U.strong_num(None) is None


def test_match_verse_classes_and_reordering():
    B, _ = U.units(U.parse_book(UGNT)[(1, 1)], hebrew=False)
    A = [sp("a", "Παῦλος", "grc:3972", "Παῦλος"), sp("b", "Θεοῦ", "grc:2316", "θεός"),   # δοῦλος missing in A
         sp("c", "Θεοῦ", "grc:2316", "θεός"), sp("d", "καὶ", "grc:2532", "καί")]          # order differs from UGNT
    mp = U.match_verse(A, B, greek=True)
    assert mp[0] == (0, "exact")
    assert {mp[1][0], mp[2][0]} <= {2, 4} and mp[1][0] != mp[2][0]
    assert mp[3] == (3, "exact")


def test_spelling_only_and_q1_merge():
    B, _ = U.units(U.parse_book(UGNT)[(1, 2)], hebrew=False)
    A = [sp("a", "μή", "grc:3361", "μή"), sp("b", "ποτε", "grc:4218", "ποτέ"), sp("c", "δεῖ", "grc:1163", "δεῖ")]
    mp = U.match_verse(A, B, greek=True)
    assert mp[0] == mp[1] == (0, "merged")           # Q1: μή ποτε -> μήποτε
    assert mp[2] == (1, "spelling_only")              # G1163 vs UGNT's G1210 convention


def test_q1_merge_needs_exact_joined_spelling():
    B, _ = U.units(U.parse_book(UGNT)[(1, 2)], hebrew=False)
    A = [sp("a", "μή", "grc:3361", "μή"), sp("b", "πω", "grc:4452", "πω")]
    assert U.match_verse(A, B, greek=True) == {}


def test_hebrew_parts_match_one_to_one_and_name_the_whole_word():
    B, _ = U.units(U.parse_book(UHB)[(1, 1)], hebrew=True)
    A = [sp("k1", "וַ", "hbo:2050b"), sp("k2", "יֵּ֨לֶךְ", "hbo:1980"),
         sp("k3", "וְ", "hbo:2050b"), sp("k4", "אִשְׁתּ֖", "hbo:0802"), sp("k5", "וֹ", "hbo:2050c")]
    mp = U.match_verse(A, B, greek=False)
    assert [mp[i][1] for i in range(5)] == ["exact", "spelling_only", "exact", "exact", "exact"]
    assert B[mp[4][0]].word.text == "וְ⁠אִשְׁתּ֖⁠וֹ" and B[mp[4][0]].part == 3   # Q2: whole word + which part


def test_map_book_maps_hebrew_verses_and_reports(tmp_path):
    (tmp_path / U.UHB_DIR).mkdir()
    (tmp_path / U.UGNT_DIR).mkdir()
    (tmp_path / U.UHB_DIR / "08-RUT.usfm").write_text(UHB, encoding="utf-8")
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE spine_words (book, chapter, verse, idx, key, surface, lemma, lexeme)")
    rows = [("RUT", 1, 1, 0, "t1", "לְ", "", "hbo:3807a"), ("RUT", 1, 1, 1, "t2", "דָוִ֑ד", "", "hbo:1732"),
            ("RUT", 1, 2, 0, "k1", "וַ", "", "hbo:2050b"), ("RUT", 1, 2, 1, "k2", "יֵּ֨לֶךְ", "", "hbo:1980"),
            ("RUT", 1, 2, 2, "k3", "זזז", "", "hbo:9998"),
            ("RUT", 1, 9, 0, "z1", "אאא", "", "hbo:0001")]
    con.executemany("INSERT INTO spine_words VALUES (?,?,?,?,?,?,?,?)", rows)
    vmap = {"RUT 1:1": "RUT 1:title", "RUT 1:2": "RUT 1:1"}   # Hebrew numbering -> English, as in PSA
    m, rep = U.map_book(con, "RUT", vmap, tmp_path)
    assert m["t2"].word.text == "לְ⁠דָוִ֑ד" and m["t2"].part == 2
    assert m["k1"].word.strong == "c:H3212" and "k3" not in m                   # Q3: unmatched -> no entry
    assert rep["classes"] == {"exact": 3, "spelling_only": 1, "unmatched": 1, "no_uw_verse": 1}
    assert rep["verses_missing_in_uw"] == ["1:9"] and rep["below_threshold"]
    assert [w["morph"] for w in rep["uhb_odd_words"]] == ["He,D"]
