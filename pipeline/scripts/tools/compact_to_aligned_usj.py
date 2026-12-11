"""Aligned USJ from a helloAO complete.json + compact-alignments (main array, .meta.json, shared _index) + the spine.

Output per book: <out>/<NN>-<BOOK>.json, the edition's USJ with every verse token wrapped in a `w` char node and every aligned
run of tokens wrapped in `zaln-s` / `zaln-e` milestones (the shape usfmtc gives Door43-style aligned USFM as USJ). Fail-closed:
a chapter whose text fingerprint differs from the one the alignment was built on, or a verse whose tokens do not match the
aligner's own reading of it, is written as plain text, without alignment. A report goes to <out>/_report.json.

Usually run for you by `make aligned-bible EDITION=<id>` (pipeline/scripts/tools/make_aligned_bible.py), which downloads the inputs.
Directly:

    PYTHONPATH=pipeline python3 pipeline/scripts/tools/compact_to_aligned_usj.py \
        --complete bibles/cmn_cu1/complete.json --compact bibles/cmn_cu1/compact-alignments \
        --verse-map _versification_eng+JHN7-52.json --spine ~/.local/share/lexeme-aligner/lexeme-spine-macula.db \
        --out bibles/cmn_cu1/usj-aligned
"""
from __future__ import annotations

import argparse
import copy
import json
import re
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

from lexeme_aligner import helloao_source, text_fingerprint as tf
from lexeme_aligner import usj_source as us

REF = re.compile(r"^([1-3A-Z][A-Z0-9]{2}) (\d+):(\w+)$")


def parse_fp_map(path: Path) -> dict[str, tuple[str, dict[int, str]]]:
    """_fingerprints.txt: BOOK FILEHASH DATE ch1 ch2 ... (`n:xxxxx` restarts the chapter count at n)."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        book, fh, chs, n = parts[0], parts[1], {}, 1
        for p in parts[3:]:
            if ":" in p:
                n, p = int(p.split(":")[0]), p.split(":")[1]
            chs[n] = p
            n += 1
        out[book] = (fh, chs)
    return out


def parse_span(s: str) -> list[int]:
    toks = []
    for part in s.split(","):
        a, _, b = part.partition("-")
        toks.extend(range(int(a), int(b) + 1) if b else [int(a)])
    return toks


def source_words(db: sqlite3.Connection, keys: set[str]) -> dict[str, dict]:
    rows = {}
    ks = sorted(keys)
    for i in range(0, len(ks), 900):
        chunk = ks[i:i + 900]
        q = f"select key, surface, lemma, lexeme, gloss, book, chapter, verse, idx from spine_words where key in ({','.join('?' * len(chunk))})"
        for k, surf, lemma, lex, gloss, b, c, v, idx in db.execute(q, chunk):
            rows[k] = {"surface": surf, "lemma": lemma, "lexeme": lex, "gloss": gloss, "ref": (b, c, v), "idx": idx}
    return rows


def verse_surfaces(db: sqlite3.Connection, book: str) -> dict[tuple[int, int], list[tuple[int, str]]]:
    out = defaultdict(list)
    for c, v, idx, surf in db.execute("select chapter, verse, idx, surface from spine_words where book=? order by chapter, verse, idx", (book,)):
        out[(c, v)].append((idx, surf))
    return out


def strong_attr(lexeme: str) -> str:
    lang, num = lexeme.split(":", 1)
    return ("H" if lang in ("hbo", "arc") else "G") + num


def annotate(doc: dict, aligned: dict[tuple[int, int], list[dict]], skip_chapters: set[int], expect: dict[tuple[int, int], list[str]],
             stats: Counter, problems: list) -> dict:
    """Walk the USJ exactly as usj_source._walk_verses does (same skip / heading rules), split each verse string into tokens and
    wrap them. `aligned[(ch, vs)]` = groups [{"tokens": set(int), "src": [attrs...]}] for that edition verse."""
    state = {"ch": 0, "vs": 0}
    pieces: dict[tuple[int, int], list[tuple[list, int, str]]] = defaultdict(list)   # verse -> [(parent list, index, text)]

    def inline(items, ctx):
        for i, it in enumerate(items):
            if isinstance(it, str):
                if (not ctx["heading"] or ctx["verse_here"]) and state["ch"] and state["vs"]:
                    pieces[(state["ch"], state["vs"])].append((items, i, it))
                continue
            t = it.get("type")
            if t == "chapter":
                block(it)
            elif t == "verse":
                if not state["ch"]:
                    continue
                m = re.match(r"(\d+)", str(it.get("number", "0")))
                state["vs"] = int(m.group(1)) if m else 0
                ctx["verse_here"] = True
            elif t in us._SKIP_TYPE:
                continue
            elif t == "char":
                if us._base_marker(it.get("marker", "")) in us._SKIP_CHAR or it.get("marker") == "w":
                    continue           # helloAO text has no \w; a \w here would need the pipe rule, so leave it alone
                inline(it.get("content") or [], ctx)
            else:
                inline(it.get("content") or [], ctx)

    def block(it):
        if isinstance(it, str):
            return
        t = it.get("type")
        if t == "chapter":
            state["ch"] = int(re.match(r"\d+", str(it.get("number", "0"))).group())
            state["vs"] = 0
            return
        if t == "para":
            marker = it.get("marker", "")
            base = us._base_marker(marker)
            if base in us._SKIP_PARA or us._SKIP_PARA_RE.match(marker or ""):
                return
            inline(it.get("content") or [], {"heading": base in us._HEADING_PARA, "verse_here": False})
            return
        if t in ("note", "figure"):
            return
        inline(it.get("content") or [], {"heading": False, "verse_here": False})

    for it in doc.get("content", []):
        block(it)

    replace: dict[int, dict[int, list]] = defaultdict(dict)       # id(parent list) -> {index: [new nodes]}
    parents: dict[int, list] = {}
    for (ch, vs), plist in pieces.items():
        toks = []                                                   # (piece no, start, end, text)
        for n, (_, _, text) in enumerate(plist):
            for s, e in us._token_spans(text):
                toks.append((n, s, e, text[s:e]))
        got = [us.strip_marks(t[3]) for t in toks]
        if got != expect.get((ch, vs), []):
            problems.append({"verse": f"{ch}:{vs}", "issue": "tokens differ from the aligner's reading; written unaligned"})
            stats["verses_token_mismatch"] += 1
            continue
        groups = [] if ch in skip_chapters else aligned.get((ch, vs), [])
        if groups and max(max(g["tokens"]) for g in groups) >= len(toks):
            problems.append({"verse": f"{ch}:{vs}", "issue": "alignment points past the verse's last token; written unaligned"})
            stats["verses_out_of_range"] += 1
            groups = []
        stats["verses_aligned" if groups else "verses_unaligned"] += 1
        tok_group = {}
        for gi, g in enumerate(groups):
            for t in g["tokens"]:
                tok_group[t] = gi
        occ_total = Counter(t[3] for t in toks)
        occ_seen = Counter()
        w_nodes = []
        for ti, t in enumerate(toks):
            occ_seen[t[3]] += 1
            w_nodes.append({"type": "char", "marker": "w", "content": [t[3]],
                            "x-occurrence": str(occ_seen[t[3]]), "x-occurrences": str(occ_total[t[3]])})
        stats["tokens"] += len(toks)
        stats["tokens_aligned"] += len(tok_group)
        # rebuild each piece: plain text between tokens, `w` nodes, milestones around each contiguous run of one group
        by_piece = defaultdict(list)
        for ti, t in enumerate(toks):
            by_piece[t[0]].append(ti)
        for n, (parent, idx, text) in enumerate(plist):
            out, pos, open_g = [], 0, None

            def close():
                nonlocal open_g
                if open_g is not None:
                    out.extend({"type": "ms", "marker": "zaln-e"} for _ in groups[open_g]["src"])
                    open_g = None

            for ti in by_piece.get(n, []):
                _, s, e, _ = toks[ti]
                g = tok_group.get(ti)
                gap = text[pos:s]
                if gap and (open_g is None or g != open_g or gap.strip()):
                    close()                                   # punctuation or a different group ends the run
                if g != open_g:
                    close()
                if gap:
                    out.append(gap)
                if g is not None and open_g is None:
                    out.extend(dict(a) for a in groups[g]["src"])
                    open_g = g
                out.append(w_nodes[ti])
                pos = e
            close()
            if text[pos:]:
                out.append(text[pos:])
            replace[id(parent)][idx] = out
            parents[id(parent)] = parent
    for pid, edits in replace.items():
        parent = parents[pid]
        for idx in sorted(edits, reverse=True):
            parent[idx:idx + 1] = edits[idx]
    return doc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--complete", type=Path, required=True)
    ap.add_argument("--compact", type=Path, required=True, help="folder with <BOOK>_<hash>.json, meta/, _index/, _fingerprints.txt")
    ap.add_argument("--verse-map", required=True, help="file name in _index/ (the edition's manifest verse_map)")
    ap.add_argument("--spine", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--fill", type=Path, help="an align-text OUT/compact folder: fills the chapters whose text changed")
    ap.add_argument("--fill-tag", default="realigned", help="x-alignment value on links taken from --fill")
    a = ap.parse_args()
    fill = None
    if a.fill:
        mf = json.loads((a.fill / "manifest.json").read_text(encoding="utf-8"))
        (iso, langv), = mf["languages"].items()
        (ed, edv), = langv["editions"].items()
        fdir = a.fill / iso[0] / iso / ed
        fidx = a.fill / "_index"
        fvmap = json.loads((fidx / edv["verse_map"]).read_text(encoding="utf-8"))["map"]
        fmap = fdir / "_fingerprints.txt"
        if fmap.exists():
            ffp = parse_fp_map(fmap)
        else:                                          # no map written: read each file's fingerprint off its name, chapters from its text
            ffp = {}
        fill = (fdir, fidx, fvmap, ffp)
        print(f"[fill] {fdir} verse_map={edv['verse_map']} fingerprint map={'yes' if ffp else 'no'}", file=sys.stderr)

    idx = a.compact / "_index"
    vmap = json.loads((idx / a.verse_map).read_text(encoding="utf-8"))["map"]
    fpmap = parse_fp_map(a.compact / "_fingerprints.txt")
    db = sqlite3.connect(a.spine)
    a.out.mkdir(parents=True, exist_ok=True)
    comp = json.loads(a.complete.read_text(encoding="utf-8"))
    report = {"source_text": str(a.complete), "books": {}}
    total = Counter()

    with tempfile.TemporaryDirectory() as tmp:
        usj_dir = Path(tmp)
        # the same text the chain aligned: helloao_source.main() also removes the eBible footnotes config/inline_notes.json lists
        tid = (comp.get("translation") or {}).get("id")
        helloao_source.to_usj(comp, usj_dir, None, helloao_source.load_inline_notes(tid) if tid else None)
        for path in sorted(usj_dir.glob("*.json")):
            book = path.stem.split("-", 1)[1]
            stats, problems = Counter(), []
            fh, want_ch = fpmap.get(book, (None, {}))
            have_book, have_ch = tf.usj_fingerprints(path)
            skip = {c for c in have_ch if want_ch.get(c) != have_ch[c][:5]}
            arr_path = a.compact / f"{book}_{fh}.json"
            if not fh or not arr_path.exists():
                skip = set(have_ch)
                problems.append({"issue": "no alignment file for this book; written unaligned"})
            # edition verses as the aligner reads them (the token lists every verse must reproduce)
            expect = {k: us.tokenize(v["text"]) for k, v in us.read_verse_ranges(path, rules={}).items()}
            aligned: dict[tuple[int, int], list[dict]] = defaultdict(list)
            surf = verse_surfaces(db, book)

            def load(arr_file: Path, meta_file: Path, index: Path, verse_map: dict, chapters: set[int] | None, tag: str | None):
                """Add one compact file's links to `aligned`; `chapters` = only edition verses in these chapters (None = all)."""
                lex = json.loads((index / f"{book}_lexemes.json").read_text(encoding="utf-8"))
                keys = json.loads((index / f"{book}_keys.json").read_text(encoding="utf-8"))
                arr = json.loads(arr_file.read_text(encoding="utf-8"))
                method = json.loads(meta_file.read_text(encoding="utf-8")).get("method") if meta_file.exists() else None
                refs = list(lex)
                if len(arr) != len(refs):
                    raise SystemExit(f"{arr_file}: {len(arr)} verses, index has {len(refs)}")
                words = source_words(db, {p for r in refs for k in keys[r] for p in k.split("+") if p})
                for i, ref in enumerate(refs):
                    if not arr[i]:
                        continue
                    m = REF.match(verse_map.get(ref, ref))
                    if not m or not m.group(3).isdigit():
                        stats["spine_verses_without_edition_verse"] += 1
                        continue
                    ev = (int(m.group(2)), int(m.group(3)))
                    if chapters is not None and ev[0] not in chapters:
                        continue
                    sc, sv = map(int, ref.split(" ")[1].split(":"))
                    occ_all = Counter(s for _, s in surf[(sc, sv)])
                    for j, entry in enumerate(arr[i].split()):
                        so, span = entry.split(":")
                        so = int(so)
                        parts = [words[k] for k in keys[ref][so].split("+") if k in words]
                        if not parts:
                            continue
                        first = parts[0]
                        occ = 1 + sum(1 for ix, s in surf[(sc, sv)] if s == first["surface"] and ix < first["idx"])
                        attrs = {"type": "ms", "marker": "zaln-s", "x-strong": strong_attr(first["lexeme"]), "x-lemma": first["lemma"] or "",
                                 "x-occurrence": str(occ), "x-occurrences": str(occ_all[first["surface"]]),
                                 "x-content": " ".join(p["surface"] for p in parts),
                                 "x-lexeme": first["lexeme"], "x-gloss": first["gloss"] or "", "x-key": keys[ref][so]}
                        if ev != (sc, sv):
                            attrs["x-source-ref"] = ref
                        if method and i < len(method) and j < len(method[i]):
                            attrs["x-method"] = {"E": "eflomal", "e": "eflomal", "G": "gloss", "g": "gloss", "f": "gapfill", "r": "residual"}.get(method[i][j], method[i][j])
                        if tag:
                            attrs["x-alignment"] = tag
                        aligned[ev].append({"tokens": set(parse_span(span)), "src": [attrs]})

            if arr_path.exists():
                load(arr_path, a.compact / "meta" / f"{book}_{fh}.meta.json", idx, vmap, None, None)
                for ev in [k for k in aligned if k[0] in skip]:
                    del aligned[ev]                       # links built on the old text of a changed chapter: never used
            filled = []
            if skip and fill:
                fdir, fidx, fvmap, ffp = fill
                fl = ffp.get(book)
                if fl:
                    fa = fdir / f"{book}_{fl[0]}.json"
                    ok = {c for c in skip if fl[1].get(c) == have_ch[c][:5]}   # the new run must be on exactly this text
                else:                                  # no map: the file named by THIS text's book fingerprint was built on it
                    fl = (tf.file_hash(have_book), {})
                    fa = fdir / f"{book}_{fl[0]}.json"
                    ok = set(skip)
                if fa and fa.exists() and ok:
                    load(fa, fdir / f"{book}_{fl[0]}.meta.json", fidx, fvmap, ok, a.fill_tag)
                    filled = sorted(ok)
                    skip -= ok
                # source words whose target tokens overlap become one group (nested milestones around the shared tokens)
                for ev, gs in aligned.items():
                    merged = []
                    for g in gs:
                        hit = [m for m in merged if m["tokens"] & g["tokens"]]
                        for m in hit:
                            merged.remove(m)
                            g = {"tokens": g["tokens"] | m["tokens"], "src": m["src"] + g["src"]}
                        merged.append(g)
                    aligned[ev] = merged
            doc = json.loads(path.read_text(encoding="utf-8"))
            doc = annotate(doc, aligned, skip, expect, stats, problems)
            (a.out / path.name).write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
            # round trip: the aligned file must read back to exactly the same verse text
            back = {k: v["text"] for k, v in us.read_verse_ranges(a.out / path.name, rules={}).items()}
            orig = {k: v["text"] for k, v in us.read_verse_ranges(path, rules={}).items()}
            if back != orig:
                problems.append({"issue": "aligned file does not read back to the original verse text"})
                stats["roundtrip_failures"] += 1
            report["books"][book] = {"alignment_file": arr_path.name if arr_path.exists() else None,
                                     "chapters_unaligned_text_changed": sorted(skip) if arr_path.exists() else "all",
                                     "chapters_filled_from_realignment": filled,
                                     **dict(stats), "problems": problems[:50]}
            total.update(stats)
    report["totals"] = dict(total)
    (a.out / "_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report["totals"], indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
