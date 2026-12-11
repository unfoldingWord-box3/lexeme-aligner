"""Download one published edition and build its aligned USJ: what made `bibles/cmn_cu1/` by hand on 2026-11-24, as one command.

    make aligned-bible EDITION=cmn_cu1                    # = python pipeline/scripts/tools/make_aligned_bible.py --edition cmn_cu1
    python pipeline/scripts/tools/make_aligned_bible.py --edition cmn_cu1 --no-realign     # skip step 4 (fast; changed chapters stay unaligned)
    python pipeline/scripts/tools/make_aligned_bible.py --edition cmn_cu1 --offline        # use what is already in bibles/<edition>/

Writes into `bibles/<edition>/` (or --out):
  complete.json, books.json        the edition's text from bible.helloao.org (helloAO editions only, for now)
  compact-alignments/              the published alignments from Hugging Face bcv-commons/compact-alignments{,-meta,-extra}
                                   (<BOOK>_<fp>.json, meta/, extra/, _fingerprints.txt) and the parts of the shared _index/ they are
                                   read with (<BOOK>_lexemes/_keys/_fn/_fn_keys.json, _source.json, the edition's verse map)
  realign/                         only when step 4 runs: realign/text-usj (the text as USJ) and realign/run (an align-text run)
  usj-aligned/                     the result: one aligned USJ per book + _report.json (compact_to_aligned_usj.py)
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

Needs the spine (`lexeme-aligner fetch-inputs --iso <iso>` puts it in ~/.local/share/lexeme-aligner, or set ALIGNER_DATA).
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import datetime as dt
import hashlib
import json
import os
import shlex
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
INDEX_KINDS = ("lexemes", "keys", "fn", "fn_keys")


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    if os.environ.get("HF_TOKEN") and url.startswith(HF):
        req.add_header("Authorization", f"Bearer {os.environ['HF_TOKEN']}")
    with urllib.request.urlopen(req, timeout=300) as r:
        return r.read()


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


def default_spine(data: Path | None) -> Path:
    from lexeme_aligner import config
    for p in ([data / "lexeme-spine-macula.db"] if data else []) + [Path(config.WORD_SPINE_DB),
                                                                    Path.home() / ".local/share/lexeme-aligner/lexeme-spine-macula.db"]:
        if p.exists():
            return p
    raise SystemExit("no spine found: run `lexeme-aligner fetch-inputs --iso <iso>` or pass --spine")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--edition", required=True, help="published edition id, e.g. cmn_cu1 (see dataset/available_books.csv)")
    ap.add_argument("--iso", help="only needed when the edition id is listed under more than one language")
    ap.add_argument("--out", type=Path, help="default: bibles/<edition>")
    ap.add_argument("--data", type=Path, default=Path(os.environ["ALIGNER_DATA"]) if os.environ.get("ALIGNER_DATA")
                    else (Path.home() / ".local/share/lexeme-aligner"), help="fetch-inputs folder (spine, priors) for align-text")
    ap.add_argument("--spine", type=Path, help="word spine db (default: from --data, else this checkout's)")
    ap.add_argument("--no-realign", action="store_true", help="leave chapters whose text changed unaligned (no align-text run)")
    ap.add_argument("--offline", action="store_true", help="download nothing: use the files already in the output folder")
    ap.add_argument("--workers", type=int, default=8, help="parallel downloads (default 8)")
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
        if provider != "bible.helloao.org":
            raise SystemExit(f"{a.edition}'s text comes from {provider!r}. Only bible.helloao.org editions are supported so far: "
                             "compact_to_aligned_usj.py reads a helloAO complete.json.")
        record["downloads"]["compact-alignments/manifest.json"] = man
        rel = f"{iso[0]}/{iso}/{a.edition}"
        dl = record["downloads"]
        for name in ("complete.json", "books.json"):
            dl[name] = save(f"{helloao_source.API}/{text_id}/{name}", out / name)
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
        rdir = out / "realign/run"
        realign = [python_for_chain(), "-m", "lexeme_aligner", "align-text", "--usj", str(usj), "--edition", a.edition, "--iso", iso,
                   "--out", str(rdir)] + (["--data", str(a.data)] if a.data and a.data.exists() else []) + (["--force"] if rdir.exists() else [])
        print("[4] re-aligning the whole text with align-text (several minutes)…", flush=True)
        run(realign, log=out / "realign/align-text.log")
        tag = f"realigned-{started[:10]}"
        run(conv + ["--fill", str(rdir / "compact"), "--fill-tag", tag])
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
    rec_path.write_text(json.dumps(record, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"done: {len(rep['books'])} books, {t.get('verses_aligned', 0)} verses aligned, "
          f"{t.get('tokens_aligned', 0)}/{t.get('tokens', 0)} tokens aligned"
          + (f", still unaligned: {left}" if left else "") + f"\n  {out / 'usj-aligned'}\n  {rec_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
