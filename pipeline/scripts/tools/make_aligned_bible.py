"""Download one published edition and build its aligned USJ: what made `bibles/cmn_cu1/` by hand on 2026-11-24, as one command.

    make aligned-bible EDITION=cmn_cu1                    # = python pipeline/scripts/tools/make_aligned_bible.py --edition cmn_cu1
    python pipeline/scripts/tools/make_aligned_bible.py --edition cmn_cu1 --no-realign     # skip step 4 (fast; changed chapters stay unaligned)
    python pipeline/scripts/tools/make_aligned_bible.py --edition cmn_cu1 --offline        # use what is already in bibles/<edition>/

Writes into `bibles/<edition>/` (or --out):
  complete.json, books.json        the edition's text from bible.helloao.org (helloAO editions, and eBible.org editions helloAO
                                   also hosts, matched by eBible id; --text-id picks one by hand)
  copyright.htm                    the text publisher's copyright page (eBible.org copr.htm) when the text is an eBible text; its
                                   copyright line, licence and terms for derived works go into LICENSE.md
  compact-alignments/README.md     the dataset's own documentation (Hugging Face dataset card)
  compact-alignments/              the published alignments from Hugging Face bcv-commons/compact-alignments{,-meta,-extra}
                                   (<BOOK>_<fp>.json, meta/, extra/, _fingerprints.txt) and the parts of the shared _index/ they are
                                   read with (<BOOK>_lexemes/_keys/_fn/_fn_keys.json, _source.json, the edition's verse map)
  realign/                         only when step 4 runs: realign/text-usj (the text as USJ) and align-text.log. The align-text run
                                   itself goes to pipeline/work/aligned-bible/<edition>/run (align-text writes nowhere else in the
                                   checkout); with an --out outside the checkout it is realign/run
  usj-aligned/                     the result: one aligned USJ per book + _report.json (compact_to_aligned_usj.py)
  manifest.yaml, LICENSE.md        the resource container's manifest and credits for step 6's aligned USFM
  make_aligned_bible.json          the run record: when, every download's URL and sha256, the steps and their commands

STEPS
  1. Find the edition in the live compact-alignments manifest: its ISO, verse map and text source.
  2. Download the text and the alignments. Alignment files carry the fingerprint of the text they were built on in their names, so
     a file already present is kept. _index/ files are always fetched again (they can be re-stamped without a name change).
  3. Check that the spine is the one the alignments were built on (_index/_source.json `spine_sha256` = the spine's own
     `macula_spine_sha256`). A different spine would map the alignments to the wrong source words, so this stops the run.
  4. Build the aligned USJ. If some chapters' text changed since the alignment was published, those chapters come out unaligned;
     then the whole text is re-aligned with `lexeme-aligner align-text` (minutes, local only) and the aligned USJ is built again,
     filling those chapters from the new run (their links carry x-alignment="realigned-<date>"). --no-realign skips this.
  5. Write manifest.yaml (rc0.2, like unfoldingWord/en_ult's) and LICENSE.md into this folder, crediting the text, UGNT/UHB,
     MACULA, the alignments and TVTMS. CC BY-SA 4.0, because UGNT/UHB are. The text's licence comes from --text-license,
     else copyright.htm, else helloAO's licence flags; a licence forbidding derived works stops the run, and a trademark the
     publisher's terms say a derived work must drop (Biblica®) is removed from the title.
  6. Write Door43 aligned USFM with every source word remapped to unfoldingWord's UGNT/UHB (usj_to_aligned_usfm.py) into
     uW/remapped_aligned/<edition>/ (--usfm-out), which copies manifest.yaml and LICENSE.md along, making that folder a
     resource container. --no-usfm skips this step.
  Steps 5-6 need bibles/original_languages/ (UGNT/UHB) and are skipped without it.

Needs the spine (`lexeme-aligner fetch-inputs --iso <iso>` puts it in ~/.local/share/lexeme-aligner, or set ALIGNER_DATA).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "pipeline"))
from lexeme_aligner import helloao_source, source_index  # noqa: E402

HF = "https://huggingface.co/datasets/bcv-commons"
UA = "lexeme-aligner-make-aligned-bible"
CONVERTER = REPO / "pipeline/scripts/tools/compact_to_aligned_usj.py"
TO_USFM = REPO / "pipeline/scripts/tools/usj_to_aligned_usfm.py"
sys.path.insert(0, str(TO_USFM.parent))
INDEX_KINDS = ("lexemes", "keys", "fn", "fn_keys")


def get(url: str, retries: int = 5, timeout: int = 60) -> bytes:
    """GET with retries: a stalled connection times out after `timeout` s and is tried again (1, 2, 4, 8 s apart).
    A 4xx other than 429 is final (a missing file stays missing)."""
    import time
    err: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        if os.environ.get("HF_TOKEN") and url.startswith(HF):
            req.add_header("Authorization", f"Bearer {os.environ['HF_TOKEN']}")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429:
                raise
            err = e
        except (urllib.error.URLError, OSError) as e:  # incl. timeouts and resets
            err = e
        if attempt < retries - 1:
            print(f"  retry {attempt + 1}/{retries - 1} after {err}: {url}", flush=True)
            time.sleep(2 ** attempt)
    raise SystemExit(f"download failed after {retries} tries ({err}): {url}")


def save(url: str, dest: Path, optional: bool = False) -> dict | None:
    """Download to dest (write-then-rename). Returns {url, sha256, bytes}; None when optional and the server has no such file."""
    try:
        raw = get(url)
    except urllib.error.HTTPError as e:
        if optional and e.code == 404:
            dest.unlink(missing_ok=True)
            return None
        raise SystemExit(f"download failed ({e.code}): {url}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_bytes(raw)
    tmp.replace(dest)
    return {"url": url, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}


def sha_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def python_for_chain() -> str:
    """align-text needs the project's dependencies (eflomal, …): the .venv when there is one."""
    venv = REPO / ".venv/bin/python"
    return str(venv) if venv.exists() else sys.executable


def run(cmd: list[str], log: Path | None = None) -> None:
    env = {**os.environ, "PYTHONPATH": str(REPO / "pipeline") + os.pathsep + os.environ.get("PYTHONPATH", "")}
    print("$ " + shlex.join(cmd), flush=True)
    if log:
        with open(log, "w") as fh:
            rc = subprocess.run(cmd, cwd=REPO, env=env, stdout=fh, stderr=subprocess.STDOUT).returncode
        if rc:
            print(log.read_text()[-3000:])
    else:
        rc = subprocess.run(cmd, cwd=REPO, env=env).returncode
    if rc:
        raise SystemExit(f"step failed (exit {rc}): {shlex.join(cmd)}" + (f"  (log: {log})" if log else ""))


def find_edition(edition: str, iso: str | None) -> tuple[str, dict, dict]:
    raw = get(f"{HF}/compact-alignments/resolve/main/manifest.json")
    langs = json.loads(raw)["languages"]
    hits = [(i, v["editions"][edition]) for i, v in langs.items() if edition in v.get("editions", {}) and (not iso or i == iso)]
    if not hits:
        raise SystemExit(f"edition {edition!r} is not in the published compact-alignments manifest"
                         + (f" under iso {iso!r}" if iso else "") + " (see dataset/available_books.csv)")
    if len(hits) > 1:
        raise SystemExit(f"edition {edition!r} is listed under several languages ({', '.join(i for i, _ in hits)}): pass --iso")
    i, ed = hits[0]
    return i, ed, {"url": f"{HF}/compact-alignments/resolve/main/manifest.json", "sha256": hashlib.sha256(raw).hexdigest()}


def helloao_copy(src: dict) -> str | None:
    """helloAO id of the same eBible text: the edition's eBible id (from its licence URL) = the one helloAO's website field names."""
    import re
    m = re.search(r"ebible\.org/(?:Scriptures/details\.php\?id=)?([\w-]+)", src.get("license_url") or "")
    if not m:
        return None
    eid = m.group(1)
    for t in json.loads((REPO / "config/dbt_catalog/helloao-translations.json").read_text())["translations"]:
        w = re.search(r"ebible\.org/(?:Scriptures/details\.php\?id=)?([\w-]+)", t.get("website") or "")
        if w and w.group(1) == eid:
            return t["id"]
    return None


def default_spine(data: Path | None) -> Path:
    from lexeme_aligner import config
    for p in ([data / "lexeme-spine-macula.db"] if data else []) + [Path(config.WORD_SPINE_DB),
                                                                    Path.home() / ".local/share/lexeme-aligner/lexeme-spine-macula.db"]:
        if p.exists():
            return p
    raise SystemExit("no spine found: run `lexeme-aligner fetch-inputs --iso <iso>` or pass --spine")


def ebible_row(website: str) -> dict | None:
    """The eBible catalog row (config/ebible/translations.csv) of a text whose website is an eBible details page."""
    m = re.search(r"[?&]id=([\w-]+)", website or "")
    f = REPO / "config" / "ebible" / "translations.csv"
    if not m or not f.exists():
        return None
    for r in csv.DictReader(f.open(encoding="utf-8-sig")):
        if r["translationId"] == m.group(1):
            return r
    return None


def ebible_id(*urls: str) -> str | None:
    """The eBible.org id in a details-page or site URL (`details.php?id=hausa`, `ebible.org/hausa/`)."""
    for u in urls:
        m = re.search(r"ebible\.org/Scriptures/details\.php\?id=([\w-]+)", u or "") or re.search(r"ebible\.org/([\w-]+)/", u or "")
        if m and m.group(1).lower() != "scriptures":
            return m.group(1)
    return None


def copyright_terms(page: Path) -> dict:
    """What the publisher's copyright page (eBible `copr.htm`, saved as copyright.htm) says: the English copyright line,
    the licence (from its creativecommons.org link, or public domain), a trademark a derived work must drop
    ("you must remove the Biblica® trademark") and the attribution a derived work must carry."""
    import html as html_mod
    raw = page.read_text(encoding="utf-8", errors="replace")
    segs = [" ".join(html_mod.unescape(re.sub(r"<[^>]+>", " ", x)).split()) for x in re.split(r"</p>|<br\s*/?>|</li>", raw, flags=re.I)]
    segs = ["".join(c for c in x if c not in "\u202a\u202b\u202c\u202d\u202e\u200e\u200f") for x in segs]
    text = " ".join(segs)
    out = {}
    cp = [x for x in segs if x.startswith("Copyright ©")] or [x for x in segs if x.lower().startswith("copyright ©")]
    if cp:
        out["copyright"] = cp[0]
    m = re.search(r"creativecommons\.org/licenses/([a-z-]+)/(\d(?:\.\d)?)", text)
    if m:
        out["license"], out["license_url"] = f"CC {m.group(1).upper()} {m.group(2)}", f"https://creativecommons.org/licenses/{m.group(1)}/{m.group(2)}/"
    elif re.search(r"public domain", text, re.I):
        out["license"] = "Public Domain"
    m = re.search(r"must remove the (\S+?)® trademark", text)
    if m:
        out["remove_trademark"] = m.group(1)
    m = re.search(r"attribute the work as follows:\s*[“\"](.+?)[”\"]", text)
    if m:
        out["attribution"] = m.group(1).strip()
    return out


def write_container(out: Path, edition: str, tr: dict, text_license: str | None, originals: dict, spine_meta: dict, today: str,
                    record: dict) -> None:
    """manifest.yaml (rc0.2, laid out like unfoldingWord/en_ult's) and LICENSE.md for the remapped aligned USFM in `out`,
    crediting every source. Written into the download folder `out`; usj_to_aligned_usfm.py copies both next to the USFM it
    writes. The projects are the books in `out/usj-aligned`, with the Door43 file names the converter gives them."""
    import yaml
    from usj_to_aligned_usfm import BOOKS, TITLES, door43_language, door43_name
    written = [b for b in BOOKS if any((out / "usj-aligned").glob(f"[0-9]*-{b}.json"))]
    filled = record.get("chapters_filled") or {}
    realigned = (f" {sum(len(c) for c in filled.values())} chapters whose text changed since publishing were re-aligned "
                 f"locally ({', '.join(filled)})." if filled else "")
    lang_code, lang = door43_language(tr["language"])
    if lang is None:
        print(f"warning: {tr['language']} is not in dataset/door43_langnames.json; the manifest keeps the ISO 639-3 code")
    lang_name = (lang or {}).get("ln") or tr.get("languageName") or tr.get("languageEnglishName") or tr["language"]
    title = None  # set below, after the publisher's terms are read
    eb = ebible_row(tr.get("website", "")) or {}
    terms = copyright_terms(out / "copyright.htm") if (out / "copyright.htm").exists() else {}
    cc = terms.get("license", "").split()
    if len(cc) > 1 and cc[0] == "CC" and "ND" in cc[1].split("-"):
        raise SystemExit(f"{edition}: {terms['license']} does not allow derived works (copyright.htm); not writing")
    lf = tr.get("license") or {}
    text_license = text_license or (f"{terms['license']} ({terms['license_url']})" if terms.get("license_url") else terms.get("license")) \
        or ("Public Domain" if lf.get("publicDomain") else "open licence per helloAO (" + ", ".join(f"{k} {v}" for k, v in lf.items()) + ")")
    tm = terms.get("remove_trademark")
    def drop_tm(name: str) -> str:   # the publisher's terms: a derived work must not carry this trademark
        return " ".join(re.sub(rf"\b{re.escape(tm)}®\s*", "", name).split()) if tm and name else name
    text_name = drop_tm(tr.get("name") or tr.get("englishName") or edition)
    copyright_ = terms.get("copyright") or eb.get("Copyright") or text_name
    cp_sentence = copyright_ if copyright_.endswith(".") else copyright_ + "."
    title = f"{text_name} (aligned to UGNT/UHB)"
    manifest = {
        "dublin_core": {
            "conformsto": "rc0.2",
            "contributor": [
                f"{copyright_} (translation text)",
                "unfoldingWord (UGNT and UHB original-language texts)",
                "Clear Bible (MACULA Greek and Hebrew)",
                "STEPBible (TVTMS versification)",
                "anaf / bcv-commons (machine word alignment)",
            ],
            "creator": "anaf (bcv-commons)",
            "description": (f"Machine word alignments of {tr.get('englishName') or tr.get('name')} to the Greek and Hebrew, "
                            "written as Door43 aligned USFM with unfoldingWord's UGNT and UHB as the source words. "
                            "Made automatically; not reviewed by people."),
            "format": "text/usfm3",
            "identifier": edition.lower(),
            "issued": today,
            "language": {"direction": tr.get("textDirection") or (lang or {}).get("ld", "ltr"), "identifier": lang_code, "title": lang_name},
            "modified": today,
            "publisher": "anaf (bcv-commons)",
            "relation": [f"hbo/uhb?v={originals['hbo_uhb']['release'].lstrip('v')}",
                         f"el-x-koine/ugnt?v={originals['el-x-koine_ugnt']['release'].lstrip('v')}"],
            "rights": "CC BY-SA 4.0",
            "source": [
                {"identifier": (tr.get("shortName") or edition).lower(), "language": lang_code, "version": eb.get("UpdateDate") or tr.get("sha256", "")[:12]},
                {"identifier": "uhb", "language": "hbo", "version": originals["hbo_uhb"]["release"].lstrip("v")},
                {"identifier": "ugnt", "language": "el-x-koine", "version": originals["el-x-koine_ugnt"]["release"].lstrip("v")},
            ],
            "subject": "Aligned Bible",
            "title": title,
            "type": "bundle",
            "version": "1",
        },
        "checking": {"checking_entity": ["anaf (machine alignment, not reviewed)"], "checking_level": "1"},
        "projects": [{"title": TITLES[BOOKS.index(b)], "versification": "ufw", "identifier": b.lower(),
                      "sort": BOOKS.index(b) + 1, "path": f"./{door43_name(b)}",
                      "categories": ["bible-ot" if BOOKS.index(b) < 39 else "bible-nt"]} for b in written],
    }
    (out / "manifest.yaml").write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False, width=100), encoding="utf-8")
    u, g = originals["hbo_uhb"], originals["el-x-koine_ugnt"]
    attribution = f"\n  {terms['attribution']}" if terms.get("attribution") else ""
    tm_note = (f" As the publisher's terms require for a derived work, the {tm}® trademark is removed from the title."
               if tm else "")
    lic = f"""*{title}*

This work is made available under the Creative Commons Attribution-ShareAlike 4.0 International License
(https://creativecommons.org/licenses/by-sa/4.0/). It is made automatically and has not been reviewed by people.
It is not a publication of unfoldingWord or of the translation's publisher. unfoldingWord® is a registered trademark of unfoldingWord.

## Sources and credits

- **Translation text:** {text_name} ({tr.get('englishName')}). {cp_sentence} Licence: {text_license}.
  {tr.get('website') or tr.get('licenseUrl') or ''} Text as served by helloAO (bible.helloao.org, translation `{tr.get('id')}`).{attribution}
- **Greek source words:** {g['name']}, {g['release']} ({g['repo']}), by unfoldingWord. {g['license']}.
- **Hebrew source words:** {u['name']}, {u['release']} ({u['repo']}), by unfoldingWord. {u['license']}.
- **Alignments:** made by anaf (bcv-commons) against MACULA Greek (Nestle 1904) and MACULA Hebrew (WLC) by Clear Bible,
  {spine_meta.get('license', 'CC BY 4.0')}; published as the `bcv-commons/compact-alignments` dataset (CC0-1.0,
  {HF}/compact-alignments).{realigned} The MACULA words were then matched to the UGNT/UHB words.
- **Versification:** TVTMS, STEPBible Data (Tyndale House, Cambridge), CC BY 4.0.

## Changes made to the sources

The translation text's words are unchanged; this is a derived work that adds USFM markup and word-alignment milestones,
made automatically. The text's publisher has not reviewed or endorsed these changes.{tm_note} The UGNT/UHB words appear only as alignment attributes
(`x-content`, `x-lemma`, `x-strong`, `x-morph`). Attributes `x-lexeme`, `x-gloss`, `x-key`, `x-method`, `x-uw` and others
starting with `x-` are this project's own.
"""
    (out / "LICENSE.md").write_text(lic, encoding="utf-8")
    return terms


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--edition", required=True, help="published edition id, e.g. cmn_cu1 (see dataset/available_books.csv)")
    ap.add_argument("--iso", help="only needed when the edition id is listed under more than one language")
    ap.add_argument("--out", type=Path, help="default: bibles/<edition>")
    ap.add_argument("--data", type=Path, default=Path(os.environ["ALIGNER_DATA"]) if os.environ.get("ALIGNER_DATA")
                    else (Path.home() / ".local/share/lexeme-aligner"), help="fetch-inputs folder (spine, priors) for align-text")
    ap.add_argument("--spine", type=Path, help="word spine db (default: from --data, else this checkout's)")
    ap.add_argument("--text-id", help="helloAO id to take the text from (default: the edition's own, or helloAO's copy of an eBible text)")
    ap.add_argument("--no-realign", action="store_true", help="leave chapters whose text changed unaligned (no align-text run)")
    ap.add_argument("--offline", action="store_true", help="download nothing: use the files already in the output folder")
    ap.add_argument("--workers", type=int, default=8, help="parallel downloads (default 8)")
    ap.add_argument("--usfm-out", type=Path, default=REPO / "uW" / "remapped_aligned",
                    help="step 5's folder; the edition goes in <usfm-out>/<edition> (default uW/remapped_aligned)")
    ap.add_argument("--no-usfm", action="store_true", help="skip step 5 (Door43 aligned USFM remapped to UGNT/UHB)")
    ap.add_argument("--text-license", help="the text's licence by name, as checked at its source, for LICENSE.md "
                                           "(default: described from helloAO's licence flags)")
    a = ap.parse_args(argv)

    out = (a.out or REPO / "bibles" / a.edition).resolve()
    ca = out / "compact-alignments"
    rec_path = out / "make_aligned_bible.json"
    started = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    record: dict = {"edition": a.edition, "started": started, "generator": "pipeline/scripts/tools/make_aligned_bible.py",
                    "args": sys.argv[1:], "downloads": {}, "steps": []}

    # 1 + 2: where the edition is, then download
    if a.offline:
        if not rec_path.exists():
            raise SystemExit(f"--offline needs an earlier run's {rec_path}")
        prev = json.loads(rec_path.read_text())
        iso, verse_map, text_id = prev["iso"], prev["verse_map"], prev["text_id"]
        record["downloads"] = prev.get("downloads", {})
        print(f"[1-2] offline: {iso}/{a.edition}, files in {out}")
    else:
        iso, ed, man = find_edition(a.edition, a.iso)
        src = ed.get("source") or {}
        provider = src.get("provider") if isinstance(src, dict) else src
        text_id = (src.get("edition") if isinstance(src, dict) else None) or a.edition
        verse_map = ed["verse_map"]
        print(f"[1] {iso}/{a.edition}: {len(ed.get('books', []))} books, verse map {verse_map}, text from {provider}")
        if a.text_id:
            text_id = a.text_id
            print(f"[1] text: helloAO {text_id} (--text-id)")
        elif provider != "bible.helloao.org":
            # an eBible text is often also on helloAO; the converter checks every chapter against the alignment's text fingerprint,
            # so a copy that differs is re-aligned or left unaligned, never misaligned
            hid = helloao_copy(src if isinstance(src, dict) else {})
            if not hid:
                raise SystemExit(f"{a.edition}'s text comes from {provider!r} and no helloAO copy of it was found. Only text on "
                                 "bible.helloao.org is supported so far (compact_to_aligned_usj.py reads a helloAO complete.json); "
                                 "pass --text-id <helloAO id> if you know one.")
            text_id = hid
            print(f"[1] text: {provider} edition, using helloAO's copy {text_id}")
        record["downloads"]["compact-alignments/manifest.json"] = man
        rel = f"{iso[0]}/{iso}/{a.edition}"
        dl = record["downloads"]
        for name in ("complete.json", "books.json"):
            dl[name] = save(f"{helloao_source.API}/{text_id}/{name}", out / name)
        # the alignments' documentation, and the text publisher's own copyright page when the text is an eBible text
        dl["compact-alignments/README.md"] = save(f"{HF}/compact-alignments/resolve/main/README.md", ca / "README.md", optional=True)
        tr = json.loads((out / "complete.json").read_text(encoding="utf-8"))["translation"]
        eid = ebible_id(*(src.get(k, "") for k in ("license_url", "url") if isinstance(src, dict)), tr.get("website", ""), tr.get("licenseUrl", ""))
        if eid:
            dl["copyright.htm"] = save(f"https://ebible.org/{eid}/copr.htm", out / "copyright.htm", optional=True)
        dl["compact-alignments/_fingerprints.txt"] = save(f"{HF}/compact-alignments-meta/resolve/main/{rel}/_fingerprints.txt",
                                                          ca / "_fingerprints.txt")
        fps = {l.split()[0]: l.split()[1] for l in (ca / "_fingerprints.txt").read_text().splitlines() if len(l.split()) >= 2}
        jobs = []  # (key, url, dest, optional, always)
        for book, fp in fps.items():
            jobs += [(f"compact-alignments/{book}_{fp}.json", f"{HF}/compact-alignments/resolve/main/{rel}/{book}_{fp}.json",
                      ca / f"{book}_{fp}.json", False, False),
                     (f"compact-alignments/meta/{book}_{fp}.meta.json",
                      f"{HF}/compact-alignments-meta/resolve/main/{rel}/{book}_{fp}.meta.json", ca / "meta" / f"{book}_{fp}.meta.json", True, False),
                     (f"compact-alignments/extra/{book}_{fp}.extra.json",
                      f"{HF}/compact-alignments-extra/resolve/main/{rel}/{book}_{fp}.extra.json", ca / "extra" / f"{book}_{fp}.extra.json", True, False)]
            jobs += [(f"compact-alignments/_index/{book}_{k}.json", f"{HF}/compact-alignments/resolve/main/_index/{book}_{k}.json",
                      ca / "_index" / f"{book}_{k}.json", k.startswith("fn"), True) for k in INDEX_KINDS]
        jobs += [(f"compact-alignments/_index/{n}", f"{HF}/compact-alignments/resolve/main/_index/{n}", ca / "_index" / n, False, True)
                 for n in ("_source.json", verse_map)]

        def do(job):
            key, url, dest, optional, always = job
            if dest.exists() and not always:  # named by text fingerprint: same name, same content
                return key, {"url": url, "sha256": sha_file(dest), "bytes": dest.stat().st_size, "cached": True}
            return key, save(url, dest, optional)

        with cf.ThreadPoolExecutor(max(1, a.workers)) as ex:
            for key, res in ex.map(do, jobs):
                if res:
                    dl[key] = res
        # files of an older upload (another fingerprint) would only confuse a reader: remove them
        keep = {Path(k).name for k in dl}
        stale = [p for d in (ca, ca / "meta", ca / "extra") if d.exists() for p in d.glob("*_*.json")
                 if p.name not in keep and p.name.split("_")[0] in fps]
        for p in stale:
            p.unlink()
        print(f"[2] downloaded {sum(1 for v in dl.values() if v and not v.get('cached'))} files "
              f"({sum(1 for v in dl.values() if v and v.get('cached'))} already present, {len(stale)} stale removed) -> {out}")
    record.update({"iso": iso, "verse_map": verse_map, "text_id": text_id})

    # 3: the spine must be the one the index was stamped with
    spine = (a.spine or default_spine(a.data)).resolve()
    want = json.loads((ca / "_index/_source.json").read_text()).get("spine_sha256")
    have = source_index.spine_sha(spine)
    record["spine"] = {"path": str(spine), "macula_spine_sha256": have, "index_expects": want}
    if want and have != want:
        raise SystemExit(f"[3] spine mismatch: the alignments were built on spine {want[:12]}…, {spine} is {have[:12] or 'unstamped'}…. "
                         "Fetch the matching spine (`lexeme-aligner fetch-inputs --iso <iso>`) or pass --spine.")
    print(f"[3] spine ok: {spine} ({have[:12]}…)")

    # 4: build, then re-align and fill if some chapters changed
    conv = [sys.executable, str(CONVERTER), "--complete", str(out / "complete.json"), "--compact", str(ca),
            "--verse-map", verse_map, "--spine", str(spine), "--out", str(out / "usj-aligned")]
    run(conv)
    record["steps"].append({"step": "aligned usj", "cmd": shlex.join(conv)})
    rep = json.loads((out / "usj-aligned/_report.json").read_text())
    changed = {b: v["chapters_unaligned_text_changed"] for b, v in rep["books"].items() if v["chapters_unaligned_text_changed"]}
    if changed:
        print(f"[4] text changed since publishing in {sum(len(c) if isinstance(c, list) else 1 for c in changed.values())} "
              f"chapter(s): " + ", ".join(f"{b} {c}" for b, c in changed.items()))
    if changed and not a.no_realign:
        usj = out / "realign/text-usj"
        comp = json.loads((out / "complete.json").read_text(encoding="utf-8"))
        cwd = os.getcwd()
        os.chdir(REPO)  # load_inline_notes reads config/ relative to the checkout
        try:
            helloao_source.to_usj(comp, usj, None, helloao_source.load_inline_notes(text_id))
        finally:
            os.chdir(cwd)
        # align-text writes only outside the checkout or under pipeline/work (its write guard): keep the run there when `out` is inside
        rdir = (REPO / "pipeline/work/aligned-bible" / a.edition / "run") if out.is_relative_to(REPO) else out / "realign/run"
        realign = [python_for_chain(), "-m", "lexeme_aligner", "align-text", "--usj", str(usj), "--edition", a.edition, "--iso", iso,
                   "--out", str(rdir), "--data", str(a.data)] + (["--force"] if rdir.exists() else [])
        # align-text needs the language's grammar facts and pooled renderings in the data folder; fetch-inputs skips what is there
        fetch = [python_for_chain(), "-m", "lexeme_aligner", "fetch-inputs", "--iso", iso, "--data", str(a.data)]
        print(f"[4] fetching the inputs align-text needs for {iso} (skips files already present)…", flush=True)
        run(fetch, log=out / "realign/fetch-inputs.log")
        record["steps"].append({"step": "fetch-inputs", "cmd": shlex.join(fetch), "log": "realign/fetch-inputs.log"})
        print("[4] re-aligning the whole text with align-text (several minutes)…", flush=True)
        run(realign, log=out / "realign/align-text.log")
        tag = f"realigned-{started[:10]}"
        run(conv + ["--fill", str(rdir / "compact"), "--fill-tag", tag])
        record["realign_run"] = str(rdir)
        record["steps"] += [{"step": "realign", "cmd": shlex.join(realign), "log": "realign/align-text.log"},
                            {"step": "aligned usj, filled", "cmd": shlex.join(conv + ["--fill", str(rdir / "compact"), "--fill-tag", tag])}]
        rep = json.loads((out / "usj-aligned/_report.json").read_text())
    elif changed:
        print("[4] --no-realign: those chapters stay unaligned")

    t = rep.get("totals", {})
    left = {b: v["chapters_unaligned_text_changed"] for b, v in rep["books"].items() if v["chapters_unaligned_text_changed"]}
    record.update({"finished": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "totals": t,
                   "chapters_filled": {b: v["chapters_filled_from_realignment"] for b, v in rep["books"].items()
                                       if v["chapters_filled_from_realignment"]},
                   "chapters_unaligned": left})

    # 5: manifest.yaml + LICENSE.md for this edition, here in the download folder; 6 copies them next to the USFM
    from lexeme_aligner import uw_originals
    usfm_dir = a.usfm_out.resolve() / a.edition
    have_orig = (uw_originals.ORIGINALS / "SOURCE.json").exists()
    if not have_orig:
        print(f"[5-6] skipped: no UGNT/UHB download in {uw_originals.ORIGINALS} (see bibles/README.md)")
    else:
        tr = json.loads((out / "complete.json").read_text(encoding="utf-8"))["translation"]
        originals = json.loads((uw_originals.ORIGINALS / "SOURCE.json").read_text(encoding="utf-8"))
        con = sqlite3.connect(f"file:{spine}?mode=ro", uri=True)
        spine_meta = dict(con.execute("SELECT key, value FROM spine_meta").fetchall())
        con.close()
        write_container(out, a.edition, tr, a.text_license, originals, spine_meta, dt.date.today().isoformat(), record)
        print(f"[5] manifest.yaml, LICENSE.md -> {out}")
    # 6: Door43 aligned USFM with the source words remapped to UGNT/UHB (copies manifest.yaml and LICENSE.md along)
    if a.no_usfm:
        print("[6] --no-usfm: skipped")
    elif have_orig:
        to_usfm = [sys.executable, str(TO_USFM), "--edition", a.edition, "--src", str(out), "--spine", str(spine),
                   "--out", str(a.usfm_out.resolve())]
        run(to_usfm)
        record["steps"].append({"step": "aligned usfm (UGNT/UHB)", "cmd": shlex.join(to_usfm)})
        record["aligned_usfm"] = str(usfm_dir)
        print(f"[6] aligned USFM -> {usfm_dir}")

    rec_path.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"done: {len(rep['books'])} books, {t.get('verses_aligned', 0)} verses aligned, "
          f"{t.get('tokens_aligned', 0)}/{t.get('tokens', 0)} tokens aligned"
          + (f", still unaligned: {left}" if left else "") + f"\n  {out / 'usj-aligned'}\n  {rec_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
