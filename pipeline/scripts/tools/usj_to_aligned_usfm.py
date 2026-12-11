"""Aligned USJ -> Door43-style aligned USFM, with every source word remapped to UGNT (NT) / UHB (OT).

Steps 3-4 of plans/aligned-usj-to-verseobjects.md. Input: `bibles/<edition>/usj-aligned/` (made by `make aligned-bible`).
Output: `uW/remapped_aligned/<edition>/`, a Door43 resource container. `make_aligned_bible.py` runs this as its last step:
  - `NN-BOOK.usfm` with Door43 numbering (01-GEN … 39-MAL, 41-MAT … 67-REV);
  - `manifest.yaml` and `LICENSE.md`, copied from the edition's download folder (make_aligned_bible.py writes them);
  - `README.md`: a note that anaf converted it (source, versions, result), then the downloaded alignment dataset's README;
  - `_report.json`: milestones by match class, unmatched words, odd UHB words, checks.

Each `\\zaln-s` gets the matched UGNT/UHB word's `x-strong`, `x-lemma`, `x-morph`, `x-occurrence`, `x-occurrences`,
`x-content` (lexeme_aligner.uw_originals). Our own attributes stay (`x-lexeme`, `x-gloss`, `x-key`, `x-method`,
`x-alignment`, `x-source-ref`), plus `x-uw` when the match is not exact (`spelling_only`, `strongs_only`, `merged`, or
`unmatched`, which keeps the MACULA attributes: decision Q3). A Hebrew prefix or suffix link names the whole UHB word (Q2).
Two of our sources that land on one UGNT/UHB word in the same run become one milestone (`x-key` joins them with `+`).
One source word linked to separated target runs is a repeated milestone around each run, as Door43 writes it (Q5).
Target words and the text between them are written exactly as in the USJ (no spaces are added to spaceless scripts).

The output carries UGNT/UHB text (CC BY-SA 4.0), so it is CC BY-SA 4.0, and the edition's own text licence must allow
derivatives; the script stops otherwise. It is not an unfoldingWord publication.

    python pipeline/scripts/tools/usj_to_aligned_usfm.py --edition HAUBIB --spine ~/.local/share/lexeme-aligner/lexeme-spine-macula.db \\
        [--books TIT,RUT] [--out uW/remapped_aligned]
"""
from __future__ import annotations

import argparse
import collections
import csv
import shutil
import datetime as dt
import json
import re
import sqlite3
import sys
from pathlib import Path


REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "pipeline"))
from lexeme_aligner import uw_originals as U  # noqa: E402

BOOKS = ("GEN EXO LEV NUM DEU JOS JDG RUT 1SA 2SA 1KI 2KI 1CH 2CH EZR NEH EST JOB PSA PRO ECC SNG ISA JER LAM EZK DAN HOS "
         "JOL AMO OBA JON MIC NAM HAB ZEP HAG ZEC MAL MAT MRK LUK JHN ACT ROM 1CO 2CO GAL EPH PHP COL 1TH 2TH 1TI 2TI TIT "
         "PHM HEB JAS 1PE 2PE 1JN 2JN 3JN JUD REV").split()
TITLES = ("Genesis|Exodus|Leviticus|Numbers|Deuteronomy|Joshua|Judges|Ruth|1 Samuel|2 Samuel|1 Kings|2 Kings|1 Chronicles|"
          "2 Chronicles|Ezra|Nehemiah|Esther|Job|Psalms|Proverbs|Ecclesiastes|Song of Songs|Isaiah|Jeremiah|Lamentations|"
          "Ezekiel|Daniel|Hosea|Joel|Amos|Obadiah|Jonah|Micah|Nahum|Habakkuk|Zephaniah|Haggai|Zechariah|Malachi|Matthew|Mark|"
          "Luke|John|Acts|Romans|1 Corinthians|2 Corinthians|Galatians|Ephesians|Philippians|Colossians|1 Thessalonians|"
          "2 Thessalonians|1 Timothy|2 Timothy|Titus|Philemon|Hebrews|James|1 Peter|2 Peter|1 John|2 John|3 John|Jude|"
          "Revelation").split("|")
UW_FIRST = ("x-strong", "x-lemma", "x-morph", "x-occurrence", "x-occurrences", "x-content")
OURS = ("x-lexeme", "x-gloss", "x-method", "x-alignment", "x-source-ref")


def door43_name(book: str) -> str:
    """Door43 file name: 01-GEN … 39-MAL, 41-MAT … 67-REV (40 is skipped)."""
    i = BOOKS.index(book) + 1
    return f"{i + (i > 39):02d}-{book}.usfm"


def door43_language(iso: str) -> tuple[str, dict | None]:
    """The language code Door43 uses for an ISO 639-3 code, and its Door43 entry: the ISO 639-1 code when there is one
    (SIL's dataset/iso-639-3.tab `Part1`, e.g. hau -> ha) and Door43 lists it (dataset/door43_langnames.json), else the code
    itself when Door43 lists it, else the code itself with no entry. Some languages have no ISO 639-1 code (cmn), so
    stay three-letter. dataset/door43_langname_overrides.json corrects Door43 entries (e.g. a native name stored in
    Zawgyi, not Unicode): its fields replace Door43's, and an entry whose `was` no longer matches is ignored with a warning."""
    names = {x["lc"]: x for x in json.loads((REPO / "dataset/door43_langnames.json").read_text(encoding="utf-8"))}
    fixes = REPO / "dataset/door43_langname_overrides.json"
    for lc, fix in (json.loads(fixes.read_text(encoding="utf-8")) if fixes.exists() else {}).items():
        if lc not in names:
            continue
        if fix.get("was") is not None and names[lc].get("ln") != fix["was"]:
            print(f"warning: Door43's name for {lc} changed; override in {fixes.name} not applied", file=sys.stderr)
            continue
        names[lc] = {**names[lc], **{k: v for k, v in fix.items() if k not in ("was", "reason", "added")}}
    with (REPO / "dataset/iso-639-3.tab").open(encoding="utf-8-sig") as f:
        part1 = {r["Id"]: r["Part1"] for r in csv.DictReader(f, delimiter="\t") if r["Part1"]}
    for code in (part1.get(iso), iso):
        if code and code in names:
            return code, names[code]
    return iso, None


def attr_text(v: str) -> str:
    return str(v).replace("\\", "/").replace('"', "'")


def milestone(a: dict) -> str:
    keys = [k for k in UW_FIRST if k in a] + [k for k in a if k not in UW_FIRST and k.startswith("x-")]
    return "\\zaln-s |" + " ".join(f'{k}="{attr_text(a[k])}"' for k in keys) + "\\*"


class BookWriter:
    def __init__(self, matches: dict, spine_surface: dict):
        self.matches, self.surface = matches, spine_surface
        self.stats = collections.Counter()
        self.unmatched = []
        self.stack = []   # per open run: [original zaln-e still to come, milestones written]
        self.out = []
        self.verse = ""

    def remap_group(self, group: list[dict]) -> list[dict]:
        """The run's source milestones -> UGNT/UHB milestones, in UGNT/UHB word order; unmatched ones last."""
        by_word, unmatched = {}, []
        for ms in group:
            keys = [k for k in ms.get("x-key", "").split("+") if k]
            ext = {k: ms[k] for k in OURS if k in ms}
            words = {(self.matches[k].word.chapter, self.matches[k].word.verse, self.matches[k].word.index) for k in keys if k in self.matches}
            if len(words) + any(k not in self.matches for k in keys) > 1:
                self.stats["joined_source_split"] += 1
            for k in keys:
                m = self.matches.get(k)
                if m is None:
                    continue
                wid = (m.word.chapter, m.word.verse, m.word.index)
                if wid in by_word:
                    a = by_word[wid]
                    if k not in a["x-key"].split("+"):
                        a["x-key"] += "+" + k
                        self.stats["same_word_joined"] += 1
                    for f in ("x-lexeme", "x-gloss", "x-method"):
                        if ext.get(f) and ext[f] not in a.get(f, "").split("+"):
                            a[f] = f"{a[f]}+{ext[f]}" if a.get(f) else ext[f]
                    continue
                w = m.word
                a = {"x-strong": w.strong, "x-lemma": w.lemma, "x-morph": w.morph, "x-occurrence": str(w.occurrence),
                     "x-occurrences": str(w.occurrences), "x-content": w.text, **ext, "x-key": k}
                if m.cls != "exact":
                    a["x-uw"] = m.cls
                by_word[wid] = a
            miss = [k for k in keys if k not in self.matches]
            if miss:
                a = {k: v for k, v in ms.items() if k not in ("type", "marker")}
                if len(miss) < len(keys):   # part of a joined source: name only the unmatched words
                    a["x-key"] = "+".join(miss)
                    a["x-content"] = " ".join(self.surface.get(k, "") for k in miss)
                a["x-uw"] = "unmatched"
                unmatched.append(a)
                self.unmatched.append({"verse": self.verse, "x-key": a["x-key"], "x-content": a.get("x-content")})
        out = [by_word[w] for w in sorted(by_word)] + unmatched
        for a in out:
            self.stats["milestones"] += 1
            self.stats[a.get("x-uw", "exact")] += 1
        return out

    def emit(self, nodes: list) -> None:
        i = 0
        while i < len(nodes):
            n = nodes[i]
            i += 1
            if isinstance(n, str):
                self.out.append(n)
                continue
            t, mk = n.get("type"), n.get("marker")
            if t == "ms" and mk == "zaln-s":
                group = [n]
                while i < len(nodes) and isinstance(nodes[i], dict) and nodes[i].get("marker") == "zaln-s":
                    group.append(nodes[i])
                    i += 1
                new = self.remap_group(group)
                self.out += [milestone(a) for a in new]
                self.stack.append([len(group), len(new)])
            elif t == "ms" and mk == "zaln-e":
                if not self.stack:
                    self.stats["unbalanced_zaln_e"] += 1
                    continue
                self.stack[-1][0] -= 1
                if self.stack[-1][0] == 0:
                    self.out.append("\\zaln-e\\*" * self.stack.pop()[1])
            elif t == "char" and mk == "w":
                self.stats["words"] += 1
                self.out.append(f'\\w {"".join(c for c in n.get("content", []) if isinstance(c, str))}|'
                                f'x-occurrence="{n.get("x-occurrence", "1")}" x-occurrences="{n.get("x-occurrences", "1")}"\\w*')
            elif t == "char":
                self.out.append(f"\\{mk} ")
                self.emit(n.get("content", []))
                self.out.append(f"\\{mk}*")
            elif t == "verse":
                self.verse = f"{self.chapter}:{n['number']}"
                self.out.append(f"\n\\v {n['number']} ")
            elif t == "chapter":
                self.chapter = n["number"]
                self.out.append(f"\n\\c {n['number']}")
            elif t == "para":
                content = n.get("content", [])
                self.out.append(f"\n\\{mk}" + (" " if content and isinstance(content[0], str) else ""))
                self.emit(content)
            elif t == "note":
                txt = "".join(c for c in n.get("content", []) if isinstance(c, str))
                self.out.append(f"\\{mk} {n.get('caller', '+')} \\ft {txt}\\{mk}*")
            elif t == "book":
                pass
            else:
                self.stats[f"skipped_{t}_{mk}"] += 1

    chapter = "0"


def check(usfm: str, writer: BookWriter, usj_words: int) -> list[str]:
    problems = []
    if writer.stats["words"] != usj_words or usfm.count("\\w ") != usj_words:
        problems.append(f"target words: USJ {usj_words}, USFM {usfm.count(chr(92) + 'w ')}")
    for seg in re.split(r"\n\\[cv] ", usfm):
        if seg.count("\\zaln-s ") != seg.count("\\zaln-e\\*"):
            problems.append(f"unbalanced milestones near: {seg[:40]!r}")
            break
    if writer.stack:
        problems.append(f"{len(writer.stack)} runs never closed")
    return problems


def count_words(nodes) -> int:
    return sum(count_words(n.get("content", [])) + (n.get("marker") == "w" and n.get("type") == "char")
               for n in nodes if isinstance(n, dict))


def out_old(folder: Path) -> list[Path]:
    """Book files of an earlier run (a book no longer converted must not linger in the container)."""
    return sorted(folder.glob("[0-9][0-9]-*.usfm")) if folder.exists() else []


APP_URL = "https://github.com/bcv-commons/anaf"


def git_commit() -> str:
    """This checkout's commit (short), with "+changes" when it has uncommitted edits; "" outside git."""
    import subprocess
    try:
        h = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain", "--untracked-files=no"], capture_output=True, text=True).stdout.strip()
        return h + ("+changes" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return ""


def write_readme(out: Path, src: Path, edition: str, tr: dict, report: dict, totals: collections.Counter) -> None:
    """README.md: a note that anaf made this folder (what from, how, with what result), then the downloaded alignment
    dataset's README (`<src>/compact-alignments/README.md`) unchanged, when there is one."""
    ms = totals["milestones"] or 1
    commit = git_commit()
    note = f"""# {edition}: aligned USFM (UGNT/UHB)

> **Converted by anaf** ({APP_URL}){f", commit `{commit}`" if commit else ""} on {report['made']}, with
> `pipeline/scripts/tools/usj_to_aligned_usfm.py` (run by `make aligned-bible EDITION={edition}`).
> Made automatically and not reviewed by people. Not a publication of unfoldingWord or of the translation's publisher.

- **Text:** {tr.get('englishName') or tr.get('name')} (helloAO `{tr.get('id')}`), its words unchanged.
- **Alignments:** `bcv-commons/compact-alignments`, made by anaf against MACULA Greek and Hebrew, with each MACULA word
  then matched to its word in unfoldingWord's UGNT {report['originals'].get('el-x-koine_ugnt', '')} / UHB
  {report['originals'].get('hbo_uhb', '')}, whose `x-strong`, `x-lemma`, `x-morph` and `x-content` the milestones carry.
- **Result:** {len(report['books'])} books, {totals['milestones']:,} alignment milestones; {100 * totals['exact'] / ms:.2f}% matched
  exactly; {totals['unmatched']:,} milestones whose source word has no UGNT/UHB match keep their MACULA attributes (`x-uw="unmatched"`).
  Per-book details: `_report.json`.
- **Licence and credits:** `LICENSE.md` (CC BY-SA 4.0). Resource-container manifest: `manifest.yaml`.
"""
    ds = src / "compact-alignments" / "README.md"
    if ds.exists():
        body = re.sub(r"\A---\n.*?\n---\n", "", ds.read_text(encoding="utf-8"), flags=re.S)   # its Hugging Face front matter
        note += ("\n---\n\nThe rest of this file is the alignment dataset's own README (without its Hugging Face metadata header), from "
                 "https://huggingface.co/datasets/bcv-commons/compact-alignments. It describes the published compact files, "
                 "not this folder.\n\n" + body.lstrip())
    (out / "README.md").write_text(note, encoding="utf-8")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--edition", required=True, help="folder under bibles/, e.g. HAUBIB")
    ap.add_argument("--spine", type=Path, required=True)
    ap.add_argument("--src", type=Path, help="the edition's folder from make_aligned_bible.py (default: bibles/<edition>)")
    ap.add_argument("--originals", type=Path, default=U.ORIGINALS)
    ap.add_argument("--out", type=Path, default=REPO / "uW" / "remapped_aligned")
    ap.add_argument("--books", help="comma-separated book codes (default: all in usj-aligned)")
    a = ap.parse_args(argv)

    src = a.src or REPO / "bibles" / a.edition
    tr = json.loads((src / "complete.json").read_text(encoding="utf-8"))["translation"]
    lf = tr.get("license") or {}
    if not lf.get("publicDomain") and lf.get("derivatives") != "allowed":
        raise SystemExit(f"{a.edition}: text licence does not allow derivatives ({lf}); not writing")
    books_info = {b["id"]: b for b in json.loads((src / "books.json").read_text(encoding="utf-8"))["books"]} \
        if (src / "books.json").exists() else {}
    originals = json.loads((a.originals / "SOURCE.json").read_text(encoding="utf-8"))
    if not a.books:   # a full run replaces the container's books; --books only rewrites those
        for old in out_old(a.out / a.edition):
            old.unlink()
    out = a.out / a.edition
    out.mkdir(parents=True, exist_ok=True)

    con = sqlite3.connect(f"file:{a.spine}?mode=ro", uri=True)
    vmap = U.english_verse_map(a.spine)
    files = {p.stem.split("-", 1)[1]: p for p in sorted((src / "usj-aligned").glob("[0-9]*-*.json"))}
    want = a.books.split(",") if a.books else [b for b in BOOKS if b in files]
    today = dt.date.today().isoformat()
    lang_code, lang = door43_language(tr["language"])   # Door43 form, as in en_ult's `\id TIT EN_ULT en_English_ltr …`
    lang_en = (lang or {}).get("ang") or tr.get("languageEnglishName") or tr.get("languageName") or ""
    report = {"edition": a.edition, "made": today, "generator": "pipeline/scripts/tools/usj_to_aligned_usfm.py",
              "originals": {k: v["release"] for k, v in originals.items() if isinstance(v, dict)}, "books": {}}
    totals = collections.Counter()
    written = []
    for book in want:
        usj = json.loads(files[book].read_text(encoding="utf-8"))
        matches, mrep = U.map_book(con, book, vmap, a.originals)
        surface = {k: s for k, s in con.execute("SELECT key, surface FROM spine_words WHERE book=?", (book,))}
        w = BookWriter(matches, surface)
        w.emit(usj["content"])
        info = books_info.get(book, {})
        name = info.get("name") or TITLES[BOOKS.index(book)]
        head = (f"\\id {book} {a.edition.upper()} {lang_code}_{lang_en}_{tr.get('textDirection') or (lang or {}).get('ld', 'ltr')} "
                f"{today} anaf\n\\usfm 3.0\n\\ide UTF-8\n\\h {info.get('commonName') or name}\n\\toc1 {info.get('title') or name}\n"
                f"\\toc2 {info.get('commonName') or name}\n\\toc3 {info.get('shortName') or book.title()}\n\\mt1 {info.get('commonName') or name}\n")
        usfm = head + "".join(w.out).lstrip("\n") + "\n"
        problems = check(usfm, w, count_words(usj["content"]))
        (out / door43_name(book)).write_text(usfm, encoding="utf-8")
        written.append(book)
        totals.update(w.stats)
        report["books"][book] = {"file": door43_name(book), "milestones": dict(w.stats), "problems": problems,
                                 "unmatched_in_links": w.unmatched, "macula_match": {k: mrep[k] for k in ("matched_pct", "classes", "below_threshold")},
                                 "uhb_odd_words": mrep["uhb_odd_words"]}
        ms = w.stats["milestones"] or 1
        print(f"{book:4} {door43_name(book):12} words {w.stats['words']:6}  milestones {w.stats['milestones']:6}  "
              f"exact {100 * w.stats['exact'] / ms:.2f}%  unmatched {w.stats['unmatched']}  {'PROBLEMS ' + str(problems) if problems else 'ok'}")
    report["totals"] = dict(totals)
    for f in ("manifest.yaml", "LICENSE.md"):
        if (src / f).exists():
            shutil.copy2(src / f, out / f)
        else:
            print(f"warning: no {f} in {src}: run make_aligned_bible.py (step 5) to write it")
    write_readme(out, src, a.edition, tr, report, totals)
    (out / "_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    ms = totals["milestones"] or 1
    print(f"total: {totals['milestones']} milestones, exact {100 * totals['exact'] / ms:.2f}%, "
          + ", ".join(f"{k} {totals[k]}" for k in ("spelling_only", "strongs_only", "merged", "unmatched",
                                                   "same_word_joined", "joined_source_split") if totals[k]) + f" -> {out}")
    return 1 if any(b["problems"] for b in report["books"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
