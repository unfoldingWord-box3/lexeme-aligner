"""Map MACULA spine words to unfoldingWord's own originals: UGNT (NT) and UHB (OT).

Step 2 of plans/aligned-usj-to-verseobjects.md. Door43 aligned USFM names its source words by UGNT/UHB's own attributes
(`strong`, `lemma`, `x-morph`, the word text and its occurrence in the verse). Our alignments name MACULA words (`x-key`).
This module finds, for each MACULA word, the UGNT/UHB word it is, so a writer can put that word's attributes on the milestone.

How a match is found, per verse:
- UGNT: one unit per word. UHB: one unit per word **part** (U+2060 in the text, `:` in `strong` and `x-morph`), because MACULA
  splits prefixes and suffixes into words of their own. A pronominal suffix part (morph `S…`) has no Strong's part.
- UHB numbers verses the English way (Hebrew numbers only as `\\va`, Psalm titles in `\\d` = verse 0 here). MACULA's OT
  verses are mapped to English first (`english_verse_map`, the same TVTMS table as compact-alignments' `_versification_eng.json`).
- UHB footnotes (where the qere lives) are skipped: Door43 aligns to the main text.
- Units are lined up in order (Needleman-Wunsch). A pair scores on spelling with accents and points removed (+2), Strong's
  number (+2) and, Greek only, lemma (+1), and needs 2. Leftovers that agree on both spelling and Strong's are then paired
  anywhere in the verse (word-order variants).

Rules decided 2026-12-11 (plan, Decisions Q1-Q4):
- Q1: two adjacent unmatched MACULA words whose spellings joined equal one unmatched UGNT word (μή ποτε -> μήποτε) both map
  to it (class `merged`). Greek only.
- Q2: the result names the whole UHB word, plus which part of it. A writer uses the whole word, as Door43 does.
- Q3: a word with no match gets no entry. The writer keeps its MACULA attributes and marks it `x-uw="unmatched"`.
- Q4: `book_report` flags a book whose matched share (exact + spelling_only + strongs_only + merged) is below 98%.

Classes: `exact` (spelling and Strong's agree; a UHB prefix part has no number), `spelling_only` (another Strong's convention,
e.g. H1980/H3212), `strongs_only` (another spelling: Greek variants, ketiv vs qere), `merged` (Q1). In the report also
`unmatched` and `no_uw_verse`.

    python -m lexeme_aligner.uw_originals --spine DB [--originals DIR] [--books TIT,RUT | --all] [--used ALIGNED_USJ_DIR] [--report OUT.json]
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sqlite3
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

WJ = "⁠"  # word joiner: UHB's separator between the parts of one word
ORIGINALS = Path(os.environ.get("ALIGNER_UW_ORIGINALS", Path(__file__).resolve().parents[2] / "bibles" / "original_languages"))
UGNT_DIR, UHB_DIR = "el-x-koine_ugnt", "hbo_uhb"
MIN_MATCHED_PCT = 98.0  # Q4
CLASSES = ("exact", "spelling_only", "strongs_only", "merged")


@dataclass(frozen=True)
class UwWord:
    """One UGNT/UHB word as it stands in the USFM. `index` is 1-based within the verse; occurrence is counted on `text`."""
    chapter: int
    verse: int
    index: int
    text: str
    strong: str
    lemma: str
    morph: str
    occurrence: int
    occurrences: int


@dataclass(frozen=True)
class Unit:
    word: UwWord
    part: int            # 1-based part of the word (always 1 in Greek)
    surface: str
    strong: str | None   # this part's Strong's (None for a UHB pronominal suffix)
    morph: str | None


@dataclass(frozen=True)
class Match:
    key: str             # MACULA word id
    word: UwWord
    part: int
    cls: str


def norm(s: str) -> str:
    """Spelling for comparison: no accents, points, punctuation, maqaf or word joiner; Greek final sigma folded."""
    s = unicodedata.normalize("NFD", s.replace(WJ, ""))
    s = "".join(c for c in s if unicodedata.category(c) not in ("Mn", "Pd", "Po", "Ps", "Pe", "Pf", "Pi", "Cf") and not c.isspace())
    return s.replace("־", "").replace("׃", "").lower().replace("ς", "σ")


def strong_num(s: str | None) -> int | None:
    """Strong's number without prefix letters or suffixes: UGNT `G39720` -> 3972 (4 digits + 1), UHB `H1121a` -> 1121,
    MACULA `2050b` -> 2050. None for a UHB prefix code (`b`, `c`, `l` …) or nothing."""
    if not s:
        return None
    d = re.sub(r"\D", "", s)
    if not d:
        return None
    if s.startswith("G") and len(d) == 5:
        d = d[:-1]
    return int(d)


_TOKEN = re.compile(r"\\c (\d+)|\\v (\d+)|\\\+?w ([^|]*)\|(.*?)\\\+?w\*")
_ATTR = re.compile(r'([\w-]+)="([^"]*)"')


def parse_book(text: str) -> dict[tuple[int, int], list[UwWord]]:
    """{(chapter, verse): [UwWord]} in text order, footnotes skipped. Words before `\\v 1` (Psalm titles) are verse 0."""
    text = re.sub(r"\\f .*?\\f\*", "", text, flags=re.S)
    raw = collections.defaultdict(list)
    c = v = 0
    for m in _TOKEN.finditer(text):
        if m.group(1):
            c, v = int(m.group(1)), 0
        elif m.group(2):
            v = int(m.group(2))
        else:
            a = dict(_ATTR.findall(m.group(4)))
            raw[(c, v)].append((m.group(3), a.get("strong", ""), a.get("lemma", ""), a.get("x-morph", "")))
    out = {}
    for ref, ws in raw.items():
        total = collections.Counter(w[0] for w in ws)
        seen = collections.Counter()
        out[ref] = []
        for i, (t, st, lem, mo) in enumerate(ws, 1):
            seen[t] += 1
            out[ref].append(UwWord(ref[0], ref[1], i, t, st, lem, mo, seen[t], total[t]))
    return out


def units(words: list[UwWord], hebrew: bool) -> tuple[list[Unit], list[UwWord]]:
    """Matching units of one verse, and the UHB words whose part counts don't fit (text vs morph vs Strong's)."""
    out, odd = [], []
    for w in words:
        if not hebrew:
            out.append(Unit(w, 1, w.text, w.strong, w.morph))
            continue
        parts = w.text.split(WJ)
        st = [s for s in w.strong.split(":") if s]
        mo = w.morph.removeprefix("He,").removeprefix("Ar,").split(":") if w.morph else []
        it = iter(st)
        st_for = [None if (i < len(mo) and mo[i].startswith("S")) else next(it, None) for i in range(len(parts))]
        if len(parts) != len(mo) or sum(1 for s in st_for if s) != len(st):
            odd.append(w)
        out += [Unit(w, i + 1, p, st_for[i], mo[i] if i < len(mo) else None) for i, p in enumerate(parts)]
    return out, odd


def _score(a: dict, b: Unit, greek: bool) -> int:
    s = 0
    sa = norm(a["surface"])
    if sa and sa == norm(b.surface):
        s += 2
    na, nb = strong_num(a["lexeme"].split(":")[-1]), strong_num(b.strong)
    if na is not None and na == nb:
        s += 2
    if greek and a.get("lemma") and b.word.lemma and norm(a["lemma"]) == norm(b.word.lemma):
        s += 1
    return s


def _classify(a: dict, b: Unit) -> str:
    se = norm(a["surface"]) == norm(b.surface)
    na, nb = strong_num(a["lexeme"].split(":")[-1]), strong_num(b.strong)
    if se and (nb is None or na == nb):
        return "exact"
    return "strongs_only" if na is not None and na == nb else "spelling_only"


def match_verse(A: list[dict], B: list[Unit], greek: bool) -> dict[int, tuple[int, str]]:
    """{index in A: (index in B, class)}. A = MACULA words ({surface, lexeme, lemma}) of one verse, B = its UGNT/UHB units."""
    n, m = len(A), len(B)
    sc = [[_score(A[i], B[j], greek) for j in range(m)] for i in range(n)]
    S = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            best = max(S[i - 1][j], S[i][j - 1])
            if sc[i - 1][j - 1] >= 2:
                best = max(best, S[i - 1][j - 1] + sc[i - 1][j - 1])
            S[i][j] = best
    mp, i, j = {}, n, m
    while i and j:
        s = sc[i - 1][j - 1]
        if s >= 2 and S[i][j] == S[i - 1][j - 1] + s:
            mp[i - 1] = j - 1
            i, j = i - 1, j - 1
        elif S[i][j] == S[i - 1][j]:
            i -= 1
        else:
            j -= 1
    # word-order variants: leftovers that agree on spelling AND Strong's, anywhere in the verse
    free = [j for j in range(m) if j not in set(mp.values())]
    for i in range(n):
        if i in mp:
            continue
        for j in free:
            if sc[i][j] >= 4:
                mp[i] = j
                free.remove(j)
                break
    out = {i: (j, _classify(A[i], B[j])) for i, j in mp.items()}
    # Q1: two adjacent unmatched MACULA words that spell one unmatched UGNT word
    if greek:
        for j in list(free):
            target = norm(B[j].surface)
            for i in range(n - 1):
                if i not in out and i + 1 not in out and target and norm(A[i]["surface"]) + norm(A[i + 1]["surface"]) == target:
                    out[i] = out[i + 1] = (j, "merged")
                    free.remove(j)
                    break
    return out


def english_verse_map(spine_db: Path) -> dict[str, str]:
    """{"BOOK C:V" spine: "BOOK C:V" English} where they differ, OT only (UGNT already numbers verses as the spine does).
    The same table compact-alignments publishes as `_index/_versification_eng.json`; "C:title" = a Psalm title."""
    from lexeme_aligner import config, versification
    saved = config.SPINE_DB
    config.SPINE_DB = Path(spine_db)  # versification reads the spine's own NT variants from config
    try:
        con = sqlite3.connect(f"file:{spine_db}?mode=ro", uri=True)
        vs = con.execute("SELECT DISTINCT book, chapter, verse FROM spine_words").fetchall()
        con.close()
        return {k: v for k, v in versification.verse_map("eng", vs).items() if k.split()[0] not in versification._NT_BOOKS}
    finally:
        config.SPINE_DB = saved


def spine_verses(con: sqlite3.Connection, book: str, vmap: dict[str, str]) -> dict[tuple[int, int], list[dict]]:
    """MACULA words of a book by (chapter, verse) in UGNT/UHB numbering."""
    out = collections.defaultdict(list)
    for c, v, key, surf, lemma, lex in con.execute(
            "SELECT chapter, verse, key, surface, lemma, lexeme FROM spine_words WHERE book=? ORDER BY chapter, verse, idx", (book,)):
        ref = (c, v)
        t = vmap.get(f"{book} {c}:{v}")
        if t:
            tc, tv = t.split(" ")[1].split(":")
            ref = (int(tc), 0 if tv == "title" else int(tv))
        out[ref].append({"key": key, "surface": surf, "lemma": lemma, "lexeme": lex or ""})
    return out


def book_file(book: str, originals: Path = ORIGINALS) -> tuple[Path, bool]:
    """(USFM file, is Hebrew) of a book in the downloaded originals."""
    for sub, hebrew in ((UGNT_DIR, False), (UHB_DIR, True)):
        hits = sorted((originals / sub).glob(f"*-{book}.usfm"))
        if hits:
            return hits[0], hebrew
    raise FileNotFoundError(f"{book}: not in {originals}/{UGNT_DIR} or {UHB_DIR}")


def map_book(con: sqlite3.Connection, book: str, vmap: dict[str, str], originals: Path = ORIGINALS):
    """-> (matches {MACULA key: Match}, report). Unmatched words have no entry (Q3)."""
    path, hebrew = book_file(book, originals)
    uw = parse_book(path.read_text(encoding="utf-8"))
    matches: dict[str, Match] = {}
    cls = collections.Counter()
    unmatched, missing, odd = [], [], []
    for ref, words in uw.items():
        odd += units(words, hebrew)[1]
    for ref, A in spine_verses(con, book, vmap if hebrew else {}).items():
        if ref not in uw:
            missing.append(f"{ref[0]}:{ref[1]}")
            cls["no_uw_verse"] += len(A)
            continue
        B, _ = units(uw[ref], hebrew)
        mp = match_verse(A, B, greek=not hebrew)
        for i, a in enumerate(A):
            if i in mp:
                j, k = mp[i]
                matches[a["key"]] = Match(a["key"], B[j].word, B[j].part, k)
                cls[k] += 1
            else:
                cls["unmatched"] += 1
                unmatched.append({"ref": f"{ref[0]}:{ref[1]}", "key": a["key"], "surface": a["surface"], "lexeme": a["lexeme"]})
    total = sum(cls.values())
    matched = sum(cls[k] for k in CLASSES)
    report = {"file": f"{path.parent.name}/{path.name}", "macula_words": total, "classes": dict(cls),
              "matched_pct": round(100 * matched / total, 2) if total else None,
              "below_threshold": bool(total) and 100 * matched / total < MIN_MATCHED_PCT,
              "verses_missing_in_uw": missing, "unmatched": unmatched,
              "uhb_odd_words": [{"ref": f"{w.chapter}:{w.verse}", "text": w.text, "strong": w.strong, "morph": w.morph} for w in odd]}
    return matches, report


def all_books(originals: Path = ORIGINALS) -> list[str]:
    return [p.stem.split("-", 1)[1] for sub in (UGNT_DIR, UHB_DIR) for p in sorted((originals / sub).glob("*-*.usfm"))]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spine", type=Path, required=True, help="MACULA word spine (lexeme-spine-macula.db)")
    ap.add_argument("--originals", type=Path, default=ORIGINALS, help=f"UGNT/UHB download (default {ORIGINALS})")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--books", help="comma-separated book codes, e.g. TIT,RUT")
    g.add_argument("--all", action="store_true", help="every book in --originals")
    ap.add_argument("--used", type=Path, help="aligned-USJ folder: also count only the MACULA words its links use (x-key)")
    ap.add_argument("--report", type=Path, help="write the full report (unmatched words, UHB odd words) here")
    a = ap.parse_args(argv)
    books = all_books(a.originals) if a.all else a.books.split(",")
    vmap = english_verse_map(a.spine)
    con = sqlite3.connect(f"file:{a.spine}?mode=ro", uri=True)
    full, totals = {}, {"NT": collections.Counter(), "OT": collections.Counter()}
    for book in books:
        matches, rep = map_book(con, book, vmap, a.originals)
        if a.used:
            used = set()
            for p in a.used.glob(f"*-{book}.json"):
                used = {k for ks in re.findall(r'"x-key": "([^"]+)"', p.read_text(encoding="utf-8")) for k in ks.split("+")}
            uc = collections.Counter(matches[k].cls if k in matches else "unmatched" for k in used)
            rep["used_by_links"] = dict(uc)
        full[book] = rep
        totals["OT" if rep["file"].startswith(UHB_DIR) else "NT"].update(rep["classes"])
        flag = "  BELOW 98%" if rep["below_threshold"] else ""
        print(f"{book:4} {rep['macula_words']:6} words  matched {rep['matched_pct']}%  {rep['classes']}"
              f"  odd UHB words {len(rep['uhb_odd_words'])}{flag}")
    for t, c in totals.items():
        n = sum(c.values())
        if n:
            print(f"{t}: {n} words, " + ", ".join(f"{k} {100 * v / n:.2f}%" for k, v in c.most_common()))
    if a.report:
        a.report.write_text(json.dumps(full, ensure_ascii=False, indent=1), encoding="utf-8")
    return 1 if any(r["below_threshold"] for r in full.values()) else 0


if __name__ == "__main__":
    sys.exit(main())
