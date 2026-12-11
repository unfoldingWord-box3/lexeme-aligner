# Plan: identify the Bibles and languages that are available

Status: draft, started 2026-12-11. Branch: `experimenting`.

## Goal

Produce one reproducible inventory that answers, for each language (ISO 639-3) and each edition:

1. **Upstream availability:** which sources hold text for it (PKF / cdn.bibel.wiki, helloAO, DBT, openbible,
   eBible, crosswire, Door43), which books and testament, and whether it is currently fetchable.
2. **Licence:** whether the licence allows us to align and publish (`config/sources.json`, eBible licence fields).
3. **Pipeline state:** not started, ingested (USJ cached), aligned locally, or published (in the live HF manifest),
   and which editions were actually chosen (`config/language_editions.json`, `config/pipeline_decisions.json`).
4. **Exclusions:** whether it is excluded or taken down (`config/language_exclusions.json`, `config/takedown.json`).

Open question for the user: is "available" mainly (1) upstream text we *could* align, or (3) what we have
*already* aligned/published? The plan covers both, but the order of steps 2 and 3 below depends on the answer.

## What already exists (observed 2026-12-11)

| Input | What it holds | Notes |
|---|---|---|
| `dataset/available_books.json` / `.csv` (first built 2026-11-24, regenerated 2026-12-11) | 1,808 languages, 2,369 editions; testament split NT 1,274 / NT+OT 520 / OT 14; per-edition book lists | Built from HF manifests (see step 1). Regenerate with `pipeline/scripts/tools/update_available_books.py`. |
| `config/dbt_catalog/catalog-index.json`, `catalog-overlap.json` | Cross-source catalog from cdn.bibel.wiki (PKF `p:`, helloAO `h:`, DBT `d:`), plus duplicate-text clusters | Read by `catalog_source.py`; ~1,876 languages per `onboard_catalog.py` docstring. Has `pending_openbible_coverage` and `pending_ebible_coverage` keys. |
| `config/dbt_catalog/dbt-catalog.json`, `helloao-translations.json` | Per-source catalogs | Pinned in `config/dbt_catalog/pin.json`. |
| `config/ebible/translations.csv` | eBible translation list | Not obviously in `catalog-index.json` yet (see `pending_ebible_coverage`). |
| `config/sources.json` | Per-edition provider + licence URL | Licence pointer only, not a licence classification. |
| `config/language_editions.json`, `language_exclusions.json`, `takedown.json` | Edition choices and exclusions | |
| `publish/*/manifest.json` (e.g. `lexeme-alignments`, `part-alignments`) | What is published, per language | Local copies of the live HF manifests. |
| `bibles/cmn_cu1/` (untracked) | One eBible edition (Chinese Union, public domain) with `books.json`, `complete.json`, `usj-aligned/`, `compact-alignments/` | Looks like a hand-made sample. Its producer is not identified yet. |
| `pipeline/work/ingest-cache/` | USJ per tag | **Absent locally** right now, so "ingested" state can't be read from disk on this machine. |

## Steps

1. **Trace the provenance of `dataset/available_books.*` and `bibles/`.** DONE 2026-12-11.
   No script in this repo, `~/Development` or git history wrote them. The source was a Claude Code session log
   (`~/.claude/projects/-Users-blm0-Development-Misc-lexeme-aligner/6e776034-….jsonl`, 2026-11-24):
   - `dataset/available_books.*` were built by an inline Python one-off from the **live HF manifests**:
     `compact-alignments` (editions and books), `lexeme-alignments` (language name, testament), then `grc` patched
     by hand from `part-alignments`. So the file means "aligned and published", not "exists upstream".
     Known flaws: `heb`'s `part-alignments`-only editions were not added the way `grc`'s were, and `mgw`, `nkn` and
     `rup` had no name.
   - `bibles/cmn_cu1/complete.json`, `books.json`: downloaded from `bible.helloao.org/api/cmn_cu1/`.
     `compact-alignments/`: downloaded from HF `bcv-commons/compact-alignments{,-meta,-extra}` (`c/cmn/cmn_cu1/`, `_index/`).
     `usj-aligned/`: written by `pipeline/scripts/adhoc/compact_to_aligned_usj.py`, with changed chapters filled from
     a local re-alignment (`--fill-tag realigned-2026-11-24`).
   Result: the one-off is now a script, `pipeline/scripts/tools/update_available_books.py` (see its docstring). It
   also writes `dataset/available_books.meta.json` with each manifest's sha256.

2. **Build the upstream inventory from the pinned catalogs** (no network).
   Use `catalog_source.all_versions()` over `catalog-index.json` + `catalog-overlap.json` to list every
   `(iso, canon, source, edition id, cluster, fetchable)`. Fold in `config/ebible/translations.csv` and the
   openbible list as extra sources. Collapse `catalog-overlap` clusters so one text hosted twice counts once.

3. **Add the pipeline and publish state.**
   Join on iso/edition: `language_editions.json` (chosen editions), `pipeline_decisions.json` (batch ledger),
   `publish/lexeme-alignments/manifest.json` and `publish/part-alignments/manifest.json` (published, with
   `content_sha256`), exclusions and takedowns. Optionally, ingest-cache state where it exists.

4. **Add book-level coverage.**
   Per edition: book list and testament. Source: the catalog where it has counts, otherwise a cheap per-source
   probe (separate, opt-in network step, same discipline as `onboard_catalog.py`: PKF/helloAO first, DBT
   second). Compare against `dataset/available_books.json` and report the differences rather than silently
   picking one.

5. **Classify licences.** Map each edition's licence to `publishable / align-only / unknown`, from
   `sources.json` and the eBible licence fields. Anything unknown stays unknown, not assumed open.

6. **Write the outputs.** A script (proposed `pipeline/lexeme_aligner/inventory.py`, exposed as
   `lexeme-aligner inventory`) that writes, under `pipeline/work/inventory/`:
   - `editions.csv`: one row per edition (iso, language name, source, edition id, cluster, testament, n_books,
     books, fetchable, licence class, pipeline state, published partitions).
   - `languages.csv`: one row per iso with roll-ups (sources, best testament, published yes/no).
   - `summary.md`: counts by source, testament, licence class and state, plus each input's sha256 and pin date.

7. **Validate.**
   - Spot-check about 10 languages by hand across sources (including `cmn`, one DBT-only, one helloAO-only).
   - Check that the published-language count equals the live HF manifest's count.
   - Test: a small fixture catalog → expected rows (`tests/test_inventory.py`).

## Out of scope

- Fetching or aligning new text. This plan only takes stock.
- Publishing the inventory to Hugging Face. If wanted later, that goes through `publish_safe.py` as a separate,
  deliberate step.

## Risks and unknowns

- Catalog pins may be stale (check `pin.json` dates against cdn.bibel.wiki). Report pin age in `summary.md`.
- Language names differ across sources. Pick one authority (proposal: the catalog's name, falling back to
  eBible) and record which one was used.
- Edition-id styles differ by source (`AAAMLT`, `aaipkf`, `aau_C01`, `cmn_cu1`). The join keys need care, and
  `catalog_source.py` already documents the `pkf_ref` quirk.
