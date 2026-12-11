"""Rebuild `dataset/available_books.{json,csv}`: which books of which editions are published, per language.

    python pipeline/scripts/tools/update_available_books.py              # fetch the live HF manifests, write, report the changes
    python pipeline/scripts/tools/update_available_books.py --dry-run    # report the changes only, write nothing
    python pipeline/scripts/tools/update_available_books.py --local      # use the repo's publish/*/manifest.json copies (no network)

WHAT "AVAILABLE" MEANS HERE: aligned and published on Hugging Face, not "exists upstream". This is the recipe a Claude session used by hand on
2026-11-24 to make the first version of these files, turned into a script:
  * editions + books : `bcv-commons/compact-alignments` manifest, plus any edition that only `bcv-commons/part-alignments` lists (e.g. grc's,
                       and the `+llm+<name>` layers). Where both list an edition and their book lists differ, compact wins and the difference
                       is reported.
  * language, testament: `bcv-commons/lexeme-alignments` manifest. A language with no name there falls back to the pinned helloAO list
                       (`config/dbt_catalog/helloao-translations.json`), then the eBible list (`config/ebible/translations.csv`).
Books are written in canonical order (`lexeme_aligner.refs.BOOK_NUMBERS`).
Language family (spreadsheet only): Glottolog's top-level family for the ISO code, from the same pinned Glottolog commit
`grambank_fetch.py` uses (CC-BY-4.0), cached in its git-ignored `pipeline/vendor/grambank/`. An isolate shows "(isolate)".

OUTPUTS (same shape as before, so existing readers keep working):
  dataset/available_books.json       {iso: {language, testament, editions: {edition: [BOOK, ...]}}}
  dataset/available_books.csv        iso,language,edition,testament,n_books,books   (one row per edition; a language with none gets one empty row)
  dataset/available_books.meta.json  when and from what: each manifest's URL or path + sha256, and which languages took a fallback name.
  dataset/available_books.xlsx       the same for people: Summary (formulas), Languages (with language family), Editions (with
                                     provider and OT/NT book counts), Notes. Styled like checking-tool-wrapper's spreadsheets/training-data.xlsx. Needs `openpyxl`; without it
                                     the spreadsheet is skipped with a warning and everything else is still written. `--no-xlsx` skips it.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import os
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "pipeline"))
from lexeme_aligner.refs import BOOK_NUMBERS  # noqa: E402

HF = "https://huggingface.co/datasets/bcv-commons/{repo}/resolve/main/manifest.json"
MANIFESTS = ("compact-alignments", "part-alignments", "lexeme-alignments")
HELLOAO = REPO / "config/dbt_catalog/helloao-translations.json"
EBIBLE = REPO / "config/ebible/translations.csv"
OUT = REPO / "dataset"


def load_manifest(repo: str, local: bool) -> tuple[dict, dict]:
    if local:
        path = REPO / "publish" / repo / "manifest.json"
        raw, src = path.read_bytes(), str(path.relative_to(REPO))
    else:
        src = HF.format(repo=repo)
        req = urllib.request.Request(src, headers={"User-Agent": "lexeme-aligner-update-available-books"})
        if os.environ.get("HF_TOKEN"):
            req.add_header("Authorization", f"Bearer {os.environ['HF_TOKEN']}")
        with urllib.request.urlopen(req, timeout=120) as r:
            raw = r.read()
    return json.loads(raw)["languages"], {"source": src, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}


def fallback_names() -> dict[str, tuple[str, str]]:
    names: dict[str, tuple[str, str]] = {}
    if EBIBLE.exists():
        for row in csv.DictReader(io.StringIO(EBIBLE.read_text(encoding="utf-8-sig"))):
            if row.get("languageNameInEnglish"):
                names.setdefault(row["languageCode"], (row["languageNameInEnglish"], "ebible"))
    if HELLOAO.exists():  # preferred over eBible: overwrite
        for t in json.loads(HELLOAO.read_text())["translations"]:
            if t.get("language") and t.get("languageEnglishName"):
                names[t["language"]] = (t["languageEnglishName"], "helloao")
    return names


def order(books) -> list[str]:
    return sorted(set(books), key=lambda b: (BOOK_NUMBERS.get(b, 999), b))


def language_families() -> tuple[dict[str, str], dict]:
    """ISO 639-3 -> Glottolog top-level family name. Fetched once into grambank_fetch's cache; empty (with a warning) if unreachable."""
    from lexeme_aligner.grambank_fetch import GLOTTOLOG_COMMIT, _fetch
    url = f"https://raw.githubusercontent.com/glottolog/glottolog-cldf/{GLOTTOLOG_COMMIT}/cldf/languages.csv"
    info = {"source": url, "glottolog_commit": GLOTTOLOG_COMMIT, "license": "CC-BY-4.0"}
    try:
        path = _fetch(url, REPO / "pipeline/vendor/grambank/glottolog_languages.csv")
    except Exception as e:  # noqa: BLE001 - the family column is a nice-to-have, never a reason to fail the run
        print(f"WARNING Glottolog not reachable ({e}): language family column left empty")
        return {}, {**info, "error": str(e)}
    raw = path.read_bytes()
    info["sha256"] = hashlib.sha256(raw).hexdigest()
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))
    names = {r["ID"]: r["Name"] for r in rows}
    # Glottolog files some ISO codes under a dialect (bos/hrv/srp, nob, twi) or a family (zza) row: take any level, a language row first.
    rank = {"language": 0, "dialect": 1, "family": 2}
    fam: dict[str, tuple[int, str]] = {}
    for r in rows:
        iso = (r.get("ISO639P3code") or "").strip()
        lvl = rank.get(r.get("Level"), 3)
        if not iso or (iso in fam and fam[iso][0] <= lvl):
            continue
        if r.get("Family_ID"):
            fam[iso] = (lvl, names.get(r["Family_ID"], r["Family_ID"]))
        elif (r.get("Is_Isolate") or "").lower() == "true":
            fam[iso] = (lvl, "(isolate)")
        elif r.get("Level") == "family":
            fam[iso] = (lvl, r["Name"])  # the code names a top-level family itself
    return {k: v for k, (_, v) in fam.items()}, info


def build(compact: dict, part: dict, lex: dict):
    names = fallback_names()
    out, rows, details, notes = {}, [], [], {"name_fallback": {}, "no_name": [], "book_disagreements": {}, "part_only_editions": [],
                               "unknown_books": set()}
    for iso in sorted(set(compact) | set(part) | set(lex)):
        L = lex.get(iso, {})
        name = L.get("language")
        if not name and iso in names:
            name, via = names[iso]
            notes["name_fallback"][iso] = f"{name} ({via})"
        if not name:
            notes["no_name"].append(iso)
        ce = compact.get(iso, {}).get("editions", {})
        pe = part.get(iso, {}).get("editions", {})
        eds = {}
        for ed in sorted(set(ce) | set(pe)):
            cb, pb = ce.get(ed, {}).get("books"), pe.get(ed, {}).get("books")
            if cb is not None and pb is not None and set(cb) != set(pb):
                notes["book_disagreements"][f"{iso}/{ed}"] = {"compact_only": order(set(cb) - set(pb)),
                                                             "part_only": order(set(pb) - set(cb))}
            if cb is None:
                notes["part_only_editions"].append(f"{iso}/{ed}")
            books = order(cb if cb is not None else pb or [])
            notes["unknown_books"] |= {b for b in books if b not in BOOK_NUMBERS}
            eds[ed] = books
            src = (ce.get(ed) or {}).get("source") or (pe.get(ed) or {}).get("source") or {}
            if isinstance(src, str):  # part-alignments' +llm layers say just "llm"
                src = {"provider": src}
            details.append({"iso": iso, "language": name or "", "edition": ed, "testament": L.get("testament") or "",
                            "books": books, "provider": src.get("provider") or "", "license_url": src.get("license_url") or "",
                            "part_only": cb is None})
        out[iso] = {"language": name, "testament": L.get("testament"), "editions": eds}
        for ed, books in eds.items():
            rows.append([iso, name or "", ed, L.get("testament") or "", len(books), " ".join(books)])
        if not eds:
            rows.append([iso, name or "", "", L.get("testament") or "", 0, ""])
    notes["unknown_books"] = sorted(notes["unknown_books"])
    return out, rows, details, notes


def diff(old: dict, new: dict) -> list[str]:
    lines = []
    for iso in sorted(set(old) - set(new)):
        lines.append(f"- language removed: {iso} ({old[iso].get('language')})")
    for iso in sorted(set(new) - set(old)):
        lines.append(f"+ language added:   {iso} ({new[iso].get('language')}): {', '.join(new[iso]['editions']) or 'no editions'}")
    for iso in sorted(set(old) & set(new)):
        o, n = old[iso], new[iso]
        for k in ("language", "testament"):
            if o.get(k) != n.get(k):
                lines.append(f"~ {iso} {k}: {o.get(k)!r} -> {n.get(k)!r}")
        oe, ne = o.get("editions", {}), n.get("editions", {})
        for ed in sorted(set(oe) - set(ne)):
            lines.append(f"- edition removed:  {iso}/{ed}")
        for ed in sorted(set(ne) - set(oe)):
            lines.append(f"+ edition added:    {iso}/{ed} ({len(ne[ed])} books)")
        for ed in sorted(set(oe) & set(ne)):
            gone, came = set(oe[ed]) - set(ne[ed]), set(ne[ed]) - set(oe[ed])
            if gone or came:
                lines.append(f"~ {iso}/{ed} books: " + " ".join([f"-{b}" for b in order(gone)] + [f"+{b}" for b in order(came)]))
    return lines


def coverage(books) -> tuple[int, int, str]:
    ot = sum(1 for b in books if BOOK_NUMBERS.get(b, 99) <= 39)
    nt = sum(1 for b in books if 40 <= BOOK_NUMBERS.get(b, 0) <= 66)
    return ot, nt, "+".join(t for t, n in (("NT", nt), ("OT", ot)) if n) or ""


def write_xlsx(path: Path, out: dict, details: list[dict], notes: dict, manifests: dict, generated_at: str,
               families: dict[str, str]) -> None:
    """Style follows checking-tool-wrapper/spreadsheets/training-data.xlsx: Cambria title and headers in Ocean blue, italic grey
    subtitle, header row 4, panes frozen at B5 with a filter, light fills marking a category, a bold totals row, a Notes sheet."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    OCEAN, GREY, LINE = "FF014263", "FF555555", "FFBBBBBB"
    FILLS = {"NT+OT": PatternFill("solid", fgColor="FFEAF6FB"), "OT": PatternFill("solid", fgColor="FFFCEBD3")}
    title_f, sub_f = Font(name="Cambria", size=16, bold=True, color=OCEAN), Font(name="Cambria", size=11, italic=True, color=GREY)
    head_f, head_fill = Font(name="Cambria", size=11, bold=True, color="FFFFFFFF"), PatternFill("solid", fgColor=OCEAN)
    head_al, head_bd = Alignment(horizontal="center", vertical="center", wrap_text=True), Border(*(Side("thin", color=LINE),) * 4)
    total_f = Font(name="Cambria", size=11, bold=True)
    day = generated_at[:10]

    def sheet(wb, name, title, subtitle, headers, widths):
        ws = wb.create_sheet(name)
        ws["A1"], ws["A1"].font = title, title_f
        ws.row_dimensions[1].height = 21
        if subtitle:
            ws["A2"], ws["A2"].font = subtitle, sub_f
        for i, (h, w) in enumerate(zip(headers, widths), 1):
            c = ws.cell(4, i, h)
            c.font, c.fill, c.alignment, c.border = head_f, head_fill, head_al, head_bd
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.row_dimensions[4].height = 31.5
        return ws

    def put(ws, r, values, fill=None, numeric=(), font=None):
        for i, v in enumerate(values, 1):
            c = ws.cell(r, i, v)
            if i in numeric:
                c.number_format = "#,##0"
            if fill:
                c.fill = fill
            if font:
                c.font = font

    def finish(ws, ncols, last):
        ws.freeze_panes = "B5"
        ws.auto_filter.ref = f"A4:{get_column_letter(ncols)}{max(last, 5)}"

    wb = Workbook()
    wb.remove(wb.active)
    summary = sheet(wb, "Summary", "Available Bibles: aligned and published books",
                    f"From the bcv-commons Hugging Face manifests on {day}. Totals are formulas over the Languages and Editions sheets.",
                    ["Testament", "Languages", "Editions", "Books (all editions)"], [16, 12, 12, 14])

    # Languages
    langs = sheet(wb, "Languages", "Languages",
                  "One row per language (ISO 639-3). Blue rows have both Testaments, orange rows the OT only, white rows the NT only.",
                  ["Language", "Code", "Language family", "Testament", "Editions", "Distinct books", "OT books", "NT books",
                   "Edition ids"], [30, 9, 24, 11, 10, 10, 9, 9, 60])
    ed_last = 4 + len(details)
    r = 5
    for iso, v in out.items():
        allb = sorted({b for bs in v["editions"].values() for b in bs}, key=lambda b: BOOK_NUMBERS.get(b, 999))
        ot, nt, _ = coverage(allb)
        t = v.get("testament") or ""
        put(langs, r, [v.get("language") or "", iso, families.get(iso, ""), t, f"=COUNTIF(Editions!$B$5:$B${ed_last},B{r})",
                       len(allb), ot, nt, ", ".join(v["editions"])], FILLS.get(t), numeric=(5, 6, 7, 8))
        r += 1
    lang_last = r - 1
    put(langs, r + 1, ["All", f"=COUNTA(B5:B{lang_last})", None, None, f"=SUM(E5:E{lang_last})"], numeric=(2, 5), font=total_f)
    finish(langs, 9, lang_last)

    # Editions
    eds = sheet(wb, "Editions", "Editions",
                "One row per published edition. Testament here is what this edition's own books cover (colours as on Languages).",
                ["Edition", "Code", "Language", "Testament", "Books", "OT books", "NT books", "Provider", "Only in part-alignments",
                 "Books list"], [24, 9, 30, 11, 9, 9, 9, 40, 12, 60])
    for i, d in enumerate(details):
        ot, nt, t = coverage(d["books"])
        put(eds, 5 + i, [d["edition"], d["iso"], d["language"], t, len(d["books"]), ot, nt, d["provider"] or "(not recorded)",
                         "yes" if d["part_only"] else "", " ".join(d["books"])], FILLS.get(t), numeric=(5, 6, 7))
    put(eds, ed_last + 2, ["All", None, None, None, f"=SUM(E5:E{ed_last})", f"=SUM(F5:F{ed_last})", f"=SUM(G5:G{ed_last})"],
        numeric=(5, 6, 7), font=total_f)
    finish(eds, 10, ed_last)

    # Summary: by testament, then by provider. Every number is a formula.
    L, E = f"Languages!$D$5:$D${lang_last}", f"Editions!$D$5:$D${ed_last}"
    tests = ["NT+OT", "NT", "OT"]
    for i, t in enumerate(tests):
        rr = 5 + i
        put(summary, rr, [t, f"=COUNTIF({L},A{rr})", f"=COUNTIF({E},A{rr})", f"=SUMIF({E},A{rr},Editions!$E$5:$E${ed_last})"],
            FILLS.get(t), numeric=(2, 3, 4))
    tr = 5 + len(tests) + 1
    put(summary, tr, ["All", f"=SUM(B5:B{tr - 2})", f"=SUM(C5:C{tr - 2})", f"=SUM(D5:D{tr - 2})"], numeric=(2, 3, 4), font=total_f)
    summary.cell(tr + 1, 1, "Languages count by the language's testament; editions and books by what each edition's own books cover.").font = sub_f

    pr = tr + 3
    for i, h in enumerate(["Provider", "Editions", "Books (all editions)"], 1):
        c = summary.cell(pr, i, h)
        c.font, c.fill, c.alignment, c.border = head_f, head_fill, head_al, head_bd
    summary.row_dimensions[pr].height = 31.5
    providers = sorted({d["provider"] or "(not recorded)" for d in details}, key=lambda p: (-sum((d["provider"] or "(not recorded)") == p
                                                                                                 for d in details), p))
    P = f"Editions!$H$5:$H${ed_last}"
    for i, p in enumerate(providers):
        rr = pr + 1 + i
        put(summary, rr, [p, f"=COUNTIF({P},A{rr})", f"=SUMIF({P},A{rr},Editions!$E$5:$E${ed_last})"], numeric=(2, 3))
    pl = pr + len(providers)
    put(summary, pl + 2, ["All", f"=SUM(B{pr + 1}:B{pl})", f"=SUM(C{pr + 1}:C{pl})"], numeric=(2, 3), font=total_f)
    summary.column_dimensions["A"].width = max(16, min(48, max(len(p) for p in providers) + 2))

    # Notes
    ns = wb.create_sheet("Notes")
    ns["A1"], ns["A1"].font = "Notes", title_f
    ns.column_dimensions["A"].width = 120
    lines = [
        "\"Available\" here means aligned and published on Hugging Face under bcv-commons, not \"exists in a source Bible catalog\". "
        "Editions and books come from the compact-alignments manifest, plus any edition only part-alignments lists (marked "
        "\"Only in part-alignments\"; these include the +llm+<name> and +parts layers). Language names and the language-level "
        "testament come from the lexeme-alignments manifest.",
        "Testament: on Languages it is the manifest's value for the language. On Editions and in the Summary's edition and book "
        "counts it is worked out from that edition's own books (OT = GEN-MAL, NT = MAT-REV).",
        "Manifests read on " + generated_at + ":\n" + "\n".join(f"  {r}: {m['source']}  sha256 {m['sha256']}" for r, m in manifests.items()),
        "Language names filled from other lists (the manifest has none): "
        + (", ".join(f"{k} = {v}" for k, v in notes["name_fallback"].items()) or "none")
        + (". Still without a name: " + ", ".join(notes["no_name"]) if notes["no_name"] else ""),
        "Language family: Glottolog's top-level family for the language's ISO 639-3 code (glottolog-cldf commit "
        + notes["families"].get("glottolog_commit", "?") + ", CC-BY-4.0). \"(isolate)\" means Glottolog classes it as an isolate. "
        "Empty means Glottolog has no language with that code (often an ISO macrolanguage code such as zho or msa): "
        + (", ".join(notes["families"].get("unmatched", [])) or "none") + ".",
        "Built by pipeline/scripts/tools/update_available_books.py in lexeme-aligner. Do not edit by hand: rerun the script, "
        "which rewrites this file with available_books.json, .csv and .meta.json.",
    ]
    for i, text in enumerate(lines, 3):
        c = ns.cell(i, 1, text)
        c.alignment = Alignment(vertical="top", wrap_text=True)
        ns.row_dimensions[i].height = 15 * (text.count("\n") + 1 + len(text) // 140)

    wb.calculation.fullCalcOnLoad = True
    wb.save(path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--local", action="store_true", help="read publish/*/manifest.json instead of fetching from Hugging Face")
    ap.add_argument("--dry-run", action="store_true", help="report the changes, write nothing")
    ap.add_argument("--no-xlsx", action="store_true", help="do not write available_books.xlsx")
    ap.add_argument("--out", type=Path, default=OUT, help="output folder (default: dataset/)")
    a = ap.parse_args(argv)

    loaded = {r: load_manifest(r, a.local) for r in MANIFESTS}
    out, rows, details, notes = build(*(loaded[r][0] for r in MANIFESTS))
    families, fam_info = language_families()
    fam_info["unmatched"] = sorted(i for i in out if i not in families) if families else []
    notes["families"] = fam_info

    jpath = a.out / "available_books.json"
    old = json.loads(jpath.read_text()) if jpath.exists() else {}
    changes = diff(old, out)

    n_ed = sum(len(v["editions"]) for v in out.values())
    print(f"languages {len(out)}, editions {n_ed}, csv rows {len(rows)}")
    for r in MANIFESTS:
        print(f"  {r}: {len(loaded[r][0])} languages, sha256 {loaded[r][1]['sha256'][:12]} ({loaded[r][1]['source']})")
    if notes["name_fallback"]:
        print("  names filled from fallback lists:", ", ".join(f"{k}={v}" for k, v in notes["name_fallback"].items()))
    if notes["no_name"]:
        print("  still no language name:", ", ".join(notes["no_name"]))
    if notes["book_disagreements"]:
        print(f"  compact vs part book lists differ for {len(notes['book_disagreements'])} edition(s) (compact used):")
        for k, v in notes["book_disagreements"].items():
            print(f"    {k}: compact-only {v['compact_only']} part-only {v['part_only']}")
    if families:
        print(f"  language family: {len(out) - len(fam_info['unmatched'])}/{len(out)} languages matched in Glottolog; "
              f"no match: {', '.join(fam_info['unmatched']) or 'none'}")
    if notes["unknown_books"]:
        print("  WARNING book codes not in refs.BOOK_NUMBERS:", notes["unknown_books"])
    print(f"changes vs {jpath.relative_to(REPO) if jpath.is_relative_to(REPO) else jpath}: {len(changes)}")
    for line in changes[:200]:
        print("  " + line)
    if len(changes) > 200:
        print(f"  ... and {len(changes) - 200} more")

    if a.dry_run:
        print("dry run: nothing written")
        return 0
    a.out.mkdir(parents=True, exist_ok=True)
    tmp = {}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["iso", "language", "edition", "testament", "n_books", "books"])
    w.writerows(rows)
    tmp["available_books.csv"] = buf.getvalue()
    tmp["available_books.json"] = json.dumps(out, ensure_ascii=False, indent=1)
    generated_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp["available_books.meta.json"] = json.dumps({
        "generated_at": generated_at,
        "generator": "pipeline/scripts/tools/update_available_books.py",
        "meaning": "books aligned and published on Hugging Face (bcv-commons), not upstream availability",
        "manifests": {r: loaded[r][1] for r in MANIFESTS},
        "counts": {"languages": len(out), "editions": n_ed},
        "language_families": notes["families"],
        **{k: notes[k] for k in ("name_fallback", "no_name", "part_only_editions", "book_disagreements")},
    }, ensure_ascii=False, indent=1)
    for name, text in tmp.items():  # write-then-rename, so a failed run never leaves a half-written file
        p = a.out / name
        p.with_suffix(p.suffix + ".tmp").write_text(text, encoding="utf-8", newline="")
        p.with_suffix(p.suffix + ".tmp").replace(p)
    written = [str(a.out / n) for n in tmp]
    if not a.no_xlsx:
        try:
            import openpyxl  # noqa: F401
        except ImportError:
            print("WARNING openpyxl is not installed: available_books.xlsx not written (pip install openpyxl)")
        else:
            x = a.out / "available_books.xlsx"
            xt = x.with_suffix(".tmp.xlsx")
            write_xlsx(xt, out, details, notes, {r: loaded[r][1] for r in MANIFESTS}, generated_at, families)
            xt.replace(x)
            written.append(str(x))
    print("wrote", ", ".join(written))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
