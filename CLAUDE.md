# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

An **offline data producer**, not a service. It aligns Bible translations word by word to the Strong's-tagged Hebrew/Greek
original and publishes the results as Hugging Face datasets under `bcv-commons/*` (main one: `lexeme-alignments`). The
Python package is `lexeme_aligner`, but its source lives at `pipeline/lexeme_aligner/` (mapped in `pyproject.toml`), not at the repo root.

Start-here docs: `docs/architecture.md` (the pipeline as it runs today: steps, inputs, outputs, publishing, measuring, where
things are in the code), `docs/data-structures.md` (schemas), `docs/benchmark.md` (gold and scoring), `config/PROVENANCE.txt`
(pins and history of every vendored input). `docs/history/` (old roadmap, pipeline-overview log with the numbered
"protections" code comments cite, LLM experiment) is kept as written: read its numbers and paths as past state.
Open improvement plans are in `plans/` (e.g. `plans/alignment-quality.md`).

## Setup and commands

```bash
pip install -e '.[ingest,publish]'    # extras: validate, llm, gold, typology, translit (see pyproject.toml)
python -m pytest tests/               # pytest; no config file. Some tests skip without node, pyarrow, usfmtc or local ingest caches
python -m pytest tests/test_cli.py::test_batch_modes   # a single test
```
On macOS the eflomal PyPI wheel fails on `-fopenmp`. `docs/align-your-own-text.md` covers the source build (`brew install libomp` first).
The Makefile uses `.venv/bin/python` when it exists, otherwise `python3`, and loads `.env` (HF token, `BIBLE_API_KEY`).

One front door, `lexeme-aligner` (= `python -m lexeme_aligner`, dispatcher in `cli.py`). Each subcommand passes its arguments
through to the underlying module, so `<subcommand> --help` shows that module's options:
```bash
lexeme-aligner run <iso> [--skip-ingest]       # full chain for one language (full_chain.py); --skip-ingest = cached text only, no network
lexeme-aligner batch --all | --isos a,b | --catalog [--include-dbt]
lexeme-aligner grammar all                     # article_bound -> derive_typology -> gram_struct
lexeme-aligner publish --list-ready            # then: publish --ready-file pipeline/work/logs/publish_ready_latest.json [--push]
lexeme-aligner fetch-inputs --iso xyz ; lexeme-aligner align-text --text DIR --edition ID --iso xyz --out OUT
lexeme-aligner status | eval ... | text-strip
make help                                      # Makefile aliases: new-language ISO=.., update-language, publish ISO=.. [PUSH=1], publish-all ...
pipeline/scripts/clean_install_test.sh --worktree   # end-to-end check of a fresh install + align-text on a public-domain sample
make available-books [LOCAL=1] [DRY_RUN=1]     # which books are published per language/edition -> dataset/available_books.* (see dataset/README.md)
make aligned-bible EDITION=cmn_cu1 [NO_REALIGN=1]   # download a published edition, build aligned USJ in bibles/<edition>/ (see bibles/README.md),
                                               # then Door43 aligned USFM remapped to UGNT/UHB in uW/remapped_aligned/<edition>/
python -m lexeme_aligner.uw_originals --spine DB --all   # how well MACULA words match UGNT/UHB words, per book
```
Individual stages can still be run directly (e.g. `python -m lexeme_aligner.run_pilot --method eflomal ...`, `export_lex`, `eval.benchmark`).

## Architecture (big picture)

- **Backbone (required input):** `pipeline/lexeme-spine-macula.db` (git-ignored, fetched; override with `ALIGNER_SPINE_DB`). Everything
  keys on the MACULA **lexeme** (`hbo:0430`, `grc:2316`). Bare Strong's is a derived bridge and is not stored in published data.
  The older BHSA spines are private A/B baselines only. Nothing derived from BHSA columns may be published (licence).
- **USJ is the seam.** Every source (PKF via the Node edge `pipeline/pkf2usfm/`, helloAO, DBT, openbible, crosswire) is converted
  to USJ on ingest (`pipeline/work/ingest-cache/usj-<tag>/`). Everything downstream is source-agnostic. A new source = a new adapter emitting USJ.
- **The chain (`full_chain.py`):** ingest → eflomal → export eflomal-only → gloss (priors bootstrapped from that export) → span extension →
  gapfill → residual eflomal → final export → `aligned_mwe` → `senses_attested` → per-edition compact/part alignments. Steps 1–3 are `onboard.py`.
  Later steps are best-effort (warn and continue) except the final export. `batch` (not the chain) writes the `config/pipeline_decisions.json` ledger entry.
- **Ensemble, additive union:** methods (eflomal, gloss, gapfill) are never merged away. Every published row carries `method` and
  `base_text` provenance (`docs/publishing-principles.md`). `compact_align` + `config/contest_rule.json` decide single-best views.
- **Source parts (since 2026-11-23):** chain runs align on the word-parts spine (`PARTS_SPINE_DB`). `part-alignments` replaces
  `compact-alignments`, which is frozen and derived by folding (`parts_fold`, `pa_fold`). See `config.py` and recent git history.
- **All paths** are in `pipeline/lexeme_aligner/config.py` and are env-overridable (`ALIGNER_*`). Output goes to `pipeline/work/` (transient,
  git-ignored). Raw per-verse `out/` jsonl is kept gzip-compressed, and readers are gzip-transparent (`align_files.AlignPath`).
- **Reproducibility is content-addressed:** eflomal is non-deterministic (~1% drift between runs). Inputs are pinned (spine sha, text sha256),
  and each partition's `content_sha256` in `manifest.json` is the release identity. Don't expect byte-identical reruns.

## Rules that matter

- **Publishing is always separate and deliberate.** The chain writes local files only. Publish through `publish_safe.py`
  (`lexeme-aligner publish`), which is a dry run unless `--push`/`PUSH=1`. It merges the selected languages into the live HF manifest and never deletes.
  Don't publish a language while its chain is running. Never put `$(MAKE)` in a publish recipe: with `.ONESHELL`, `make -n` would execute it for real.
- **Vendored inputs are pinned.** When updating anything under `pipeline/vendor/` (or a spine), record version + sha256 in `config/PROVENANCE.txt`
  (and `config/align_inputs.json` where applicable). Commit messages prefixed `PROVENANCE:` do exactly this.
- **Generated, never hand-edited:** `config/gram_struct/` (`gram_struct --build`), `config/edition_struct/`, `publish/alignment-conventions/`
  (`conventions --build`), `publish/*/pipeline_decisions.json` copies. Under `publish/`, only each dataset's `manifest.json`, `README.md` and small
  companions are tracked. Bulk data is git-ignored.
- **Benchmark-side fixes stay benchmark-side:** `greek_morph_strong.json` and `hebrew_lexeme_strong.json` adjust scoring only, never published fields.
- The LLM-alignment experiment (`eval/llm_align`, `make llm-align`) is opt-in, never part of the chain, and spends money unless `PROVIDER=mock`
  or `--dry-run`.
- **Door43 aligned USFM** (`plans/aligned-usj-to-verseobjects.md`): `make_aligned_bible.py` writes `manifest.yaml` and `LICENSE.md`
  into `bibles/<edition>/`, and `usj_to_aligned_usfm.py` copies them next to the USFM. The source words come from unfoldingWord's
  UGNT/UHB (downloaded to `bibles/original_languages/`, pinned in its `SOURCE.json`), matched to MACULA words by `uw_originals.py`. The
  output is therefore CC BY-SA 4.0, and the text's own licence must allow derivatives. It is not an unfoldingWord publication:
  never name unfoldingWord as its creator or publisher (trademark). Language codes follow Door43 (ISO 639-1 where one exists,
  via `dataset/iso-639-3.tab` and `dataset/door43_langnames.json`). Fix a wrong Door43 entry (e.g. Burmese `my`, whose
  native name Door43 stores in Zawgyi, not Unicode) in `dataset/door43_langname_overrides.json`, never in the downloaded
  list. Each override keeps the old value in `was` and is skipped with a warning if Door43's entry changes.
- A/B-test a span-extension flag on gold with `pipeline/scripts/tools/measure_flag.py` (it writes to a scratch folder and only reads live output).
