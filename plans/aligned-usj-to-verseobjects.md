# Plan: aligned USJ → Door43-style aligned USFM, remapped to UGNT/UHB

Status: draft, started 2026-12-11. Branch: `experimenting`.
(File name kept from the first version of this plan, which targeted usfm-js verseObjects. That target was dropped on
2026-12-11; see "Scope changes".)

## Goal

Turn the aligned USJ we produce (`bibles/<edition>/usj-aligned/<NN>-<BOOK>.json`, made by `make aligned-bible`) into
**aligned USFM in the Door43 form**: every target word a `\w` with occurrence counts, every aligned run wrapped in
`\zaln-s … \zaln-e\*` milestones whose source word is a word of unfoldingWord's own originals (UGNT for the NT, UHB for the
OT), so `x-strong`, `x-lemma`, `x-morph`, `x-content` and the source occurrence counts are UGNT/UHB's own. Door43 tools
(translationCore and others) read this format directly. Anything that needs verseObjects can get them from this USFM with
usfm-js's `toJSON()`.

## Scope changes

- 2026-12-11: **output is aligned USFM, not verseObjects.** The usfm-js step (and its `npm i`) is out.
- 2026-12-11: **source words are remapped to UGNT/UHB** instead of building Door43 Strong's and morph codes from MACULA.

## Input: our aligned USJ (as observed 2026-12-11)

- **Generic USJ** is the JSON form of USFM/USX from the USFM technical committee (`type: "USJ"`, `version: "3.0"`, a
  `content` tree of `book` / `chapter` / `para` / `verse` / `char` / `ms` nodes). There is no copy of the USJ spec in this
  repo. The repo only describes its role: `advanced-docs/architecture.md` § "Canonical internal format: USJ",
  `advanced-docs/aligner-plan.md` § 1. The spec lives with the USFM/USX docs (docs.usfm.bible, GitHub `usfm-bible/tcdocs`;
  not checked in this session).
- **Our aligned variant** is documented only in the docstring of `pipeline/scripts/tools/compact_to_aligned_usj.py`. Shape:
  - every target token is `{"type":"char","marker":"w","content":["神"],"x-occurrence":"1","x-occurrences":"2"}`;
  - an aligned run is `{"type":"ms","marker":"zaln-s", ...attrs}` + its `w` nodes + `{"type":"ms","marker":"zaln-e"}`. A run
    aligned to N source words opens N `zaln-s` and closes with N `zaln-e`, which is already USFM's own milestone form;
  - `zaln-s` attributes: `x-strong` (`G2316`), `x-lemma`, `x-occurrence`, `x-occurrences`, `x-content` (MACULA surface),
    plus our own `x-lexeme` (`grc:2316`), `x-gloss`, `x-key` (MACULA word id), `x-method`, and `x-alignment` on re-aligned links;
  - punctuation and unaligned text stay plain strings; unaligned tokens are bare `w` nodes;
  - `usj-aligned/_report.json` lists chapters left unaligned.

## Output: Door43 aligned USFM

What a Door43 aligned word looks like (attribute set from usfm-js's `verseObjects.md` and its aligned test files in
`/Users/blm0/Development/Electron/usfm-js/__tests__/resources/*.aligned.usfm`):

```
\v 1 \zaln-s |x-strong="G39720" x-lemma="Παῦλος" x-morph="Gr,N,,,,,NMS," x-occurrence="1" x-occurrences="1" x-content="Παῦλος"\*\w Paul|x-occurrence="1" x-occurrences="1"\w*\zaln-e\*,
```

Things to confirm against a real Door43 aligned book in step 3, not assumed: attribute order, header lines (`\id`, `\usfm`,
`\ide`, `\h`, `\toc1-3`, `\mt`), how a source word aligned to non-adjacent target words is written, and spacing around
milestones.

## Decisions

| Topic | Decision (2026-12-11) |
|---|---|
| Output format | Door43 aligned USFM. No verseObjects |
| Source word | The matching UGNT (NT) / UHB (OT) word, found by step 2. Its `strong`, `lemma`, `x-morph` and surface give `x-strong`, `x-lemma`, `x-morph`, `x-content`. Source `x-occurrence`/`x-occurrences` are counted on UGNT/UHB surfaces within the verse, as Door43 does |
| Our extra attributes | Kept on `\zaln-s` (`x-lexeme`, `x-gloss`, `x-key`, `x-method`, `x-alignment`). USFM allows any `x-` attribute |
| Spaces | Written only where the edition's text has them. Never invent spaces for spaceless scripts (Chinese) |
| Unaligned chapters and words | Written as `\w` words with no milestone, and counted in the report |
| Licence | UGNT and UHB are CC BY-SA 4.0, so the output carries ShareAlike text (lemma, morph, surface). Fine for local use. Publishing would need CC BY-SA and attribution |
| Q1: two MACULA words → one UGNT word (μή ποτε → μήποτε) | Merge both onto the one UGNT word, **only** when the two are adjacent and their spellings joined (accents removed) equal the UGNT word exactly. Otherwise they stay unmatched (Q3) |
| Q2: a link to only part of a UHB word (prefix בְּ alone, or the stem without it) | The milestone's source word is the **whole UHB word**, as Door43 aligns. The part stays recorded in our `x-key` |
| Q3: a MACULA word with no UGNT/UHB match | Keep its MACULA attributes, marked `x-uw="unmatched"`. Nothing is guessed and no link is dropped. The report counts them, since Door43 tools may not find such a word in UGNT/UHB |
| Q4: are the match rates good enough | Yes (about 99.5% of NT and 99.9% of OT words matched). The per-book report **flags any book below 98% matched** (exact + spelling only + Strong's only) |
| Q5: one UGNT/UHB word linked to target words that are not adjacent (incl. two of our links landing on one UHB word) | Written **the way Door43's own aligned books write it**: found in step 3 to be a repeated milestone with the same source attributes around each separated run |

Q1–Q5 were open questions with recommendations; all five recommendations were accepted on 2026-12-11.

## Open questions

None open. New ones go here as a table (question, options, recommendation, step it blocks) and move to Decisions with the
date when answered.

## Steps

1. ~~**Settle the decisions**~~ Done 2026-12-11 (table above).
2. ~~**Remap the source words to UGNT and UHB.**~~ **Done 2026-12-11.** The originals are in `bibles/original_languages/` (UGNT v0.34, UHB v3.0.0,
   pinned in its `SOURCE.json`). Module: `pipeline/lexeme_aligner/uw_originals.py`, tests `tests/test_uw_originals.py`: MACULA word id (`x-key`) →
   UGNT/UHB word (+ for Hebrew, which part of it).
   - **Results, 2026-12-11** (all 66 books; rerun with `python -m lexeme_aligner.uw_originals --spine DB --all [--used DIR] [--report OUT]`):

     | | MACULA words | exact | spelling only | Strong's only | unmatched | no uW verse |
     |---|---|---|---|---|---|---|
     | NT → UGNT | 137,779 | 98.25% | 0.71% | 0.54% | 0.48% | 0.02% |
     | OT → UHB parts | 469,476 | 99.05% | 0.65% | 0.18% | 0.12% | 0 |

     Restricted to the words HAUBIB's alignments actually use: NT 97.28% exact / 0.33% unmatched; OT 98.33% / 0.10%.
     - *spelling only*: the right word under another Strong's convention (δεῖ G1163 vs G12100; הלך H1980 vs H3212).
     - *Strong's only*: the right word in another spelling. Greek variants (σωφρονίζωσιν/σωφρονίζωσι) and Hebrew ketiv/qere:
       MACULA has the qere (read form), UHB's main text the ketiv (written form) with the qere in a footnote.
     - *unmatched*: NT, mostly real differences between Nestle 1904 and UGNT (JHN 1:19 πρὸς αὐτὸν absent in UGNT), plus
       compounds split in MACULA (μή ποτε vs μήποτε). OT, qere-only words (read, not written: אֵלַי RUT 3:5, 3:17), which UHB
       has only in footnotes.
     - *no uW verse*: MRK 16:99, MACULA's number for the shorter ending.
   - Built into the matcher, and needed in the module:
     - Match within each verse, in order, on spelling with accents and points removed, Strong's number and (Greek) lemma.
       Then pair leftovers that agree on both spelling and Strong's anywhere in the verse (word-order variants, TIT 2:13).
     - Hebrew matches MACULA words to UHB word **parts** (U+2060 in the text, `:` in `strong` and `x-morph`). A pronominal
       suffix (morph `Sp3ms` …) has no Strong's part. MACULA splits the suffix too, so parts pair one to one.
     - **UHB numbers verses the English way** (`\v`), with the Hebrew numbers only as `\va`, and Psalm titles in `\d`. Map
       MACULA's Hebrew verse numbers through `_versification_eng.json` first. Without it the OT came out at 93.2% exact.
     - UHB footnote words (the qere) are skipped: Door43 aligns to the main text only.
     - 114 UHB words have part counts that don't fit (e.g. RUT 2:12 כְּנָפָֽי⁠ו with morph `He,D`, a UHB data error). The report lists them
       (`uhb_odd_words`). (The trial's "193" counted word parts, not words.)
   - Rules Q1–Q4 (Decisions) are built in. With them: NT 0.44% unmatched, 0.04% merged (54 words, all μή ποτε → μήποτε);
     OT unaffected. Every book is above 98% matched (lowest JUD 99.12%), so none is flagged. Of the 277,378 MACULA words
     HAUBIB's links use: 98.09% exact, 1.27% spelling only, 0.49% Strong's only, 0.16% unmatched.
   - API for step 4: `map_book(con, book, english_verse_map(spine), originals)` → `{x-key: Match(word, part, cls)}` + report.
     `Match.word` is the whole UGNT/UHB word with its `text`, `strong`, `lemma`, `morph`, `occurrence`, `occurrences`.
3. ~~**Spike the USFM writer on HAUBIB TIT and RUT.**~~ **Done 2026-12-11.** Reference: `unfoldingWord/en_ult` master
   `57-TIT.usfm`, `08-RUT.usfm`, `manifest.yaml` (fetched to a scratch folder, not kept). Found:
   - **Q5 settled:** Door43 repeats the milestone, with identical source attributes, around each separated target run
     (in most verses of en_ult TIT, e.g. ἐκλεκτῶν in 1:1). Our USJ already writes one run per contiguous span, so the
     writer keeps that.
   - **Q2 confirmed:** a UHB milestone carries the whole word (`x-content="וַ⁠יְהִ֗י"`, `x-strong="c:H1961"`, `x-morph="He,C:Vqw3ms"`).
   - Attribute order `x-strong x-lemma x-morph x-occurrence x-occurrences x-content`; header `\id \usfm \ide \h \toc1-3 \mt1`;
     Door43 file numbers skip 40 (41-MAT … 67-REV). en_ult puts each `\w` on its own line; we keep the text's own spacing
     instead (Chinese has none), which USFM treats the same.
4. ~~**Write the converter**~~ **Done 2026-12-11:** `pipeline/scripts/tools/usj_to_aligned_usfm.py`, step 6 of
   `make aligned-bible`. Output **`uW/remapped_aligned/<edition>/`** (decided by the user 2026-12-11): `NN-BOOK.usfm` +
   `_report.json`, plus `manifest.yaml` and `LICENSE.md` copied from the download folder.
   - **Manifest and licence** (user, 2026-12-11): written by `make_aligned_bible.py` (step 5) into `bibles/<edition>/`, then
     copied by the converter. `manifest.yaml` follows en_ult's rc0.2 layout (dublin_core, checking, projects) with
     `rights: CC BY-SA 4.0`, the text, UHB and UGNT as `source`, and contributors for the text's publisher, unfoldingWord
     (UGNT/UHB), Clear Bible (MACULA), STEPBible (TVTMS) and anaf (the alignments). Creator and publisher are anaf
     (bcv-commons), not unfoldingWord. `LICENSE.md` gives the full credits and says it is not an unfoldingWord publication.
     `--text-license` names the text's licence (else it is described from helloAO's licence flags). A text whose licence
     forbids derivatives is refused.
   - **Language codes** (user, 2026-12-11): the manifest names the language the way Door43 does: the ISO 639-1 code
     (`hau` → `ha`, from SIL's `dataset/iso-639-3.tab`) when Door43's list (`dataset/door43_langnames.json`) has it, else
     the ISO 639-3 code (`cmn` has no ISO 639-1 code; Door43 lists `cmn` and, separately, `zh`). The title is Door43's
     native name (`ln`).
   - Two of our sources joined with `+` in one `x-key` (2,070 milestones in HAUBIB) are split when they land on different
     UGNT/UHB words; two that land on one word become one milestone.
   - **HAUBIB, all 66 books:** 286,076 milestones; 98.10% exact, 3,581 spelling only, 1,404 Strong's only, 438 unmatched
     (kept with MACULA attributes, `x-uw="unmatched"`). Target words equal the USJ's in every book, milestones balance in
     every verse, and every book parses with `usfmtc`.
5. **Checks.** Each must pass before the converter counts as done:
   - every target word in the USJ appears once, in order, in the USFM, and the verse text read back (`usfmtc`) equals the
     edition's verse text;
   - every link in the USJ is in the USFM, remapped or marked `x-uw="unmatched"`, and milestones balance in every verse;
   - source `x-occurrence`/`x-occurrences` agree with a recount on UGNT/UHB;
   - a test on a small fixture: one multi-source run, one Hebrew prefix link, one unmatched word, one unaligned verse,
     one verse bridge.
6. **Run on `cmn_cu1`** (HAUBIB done) and update `bibles/README.md`.
7. **Document the aligned-USJ and aligned-USFM shapes** in `docs/data-structures.md`, so the docstrings are no longer the
   only description.

## Out of scope

- verseObjects (dropped 2026-12-11). usfm-js can make them from the USFM if ever needed.
- Publishing the aligned USFM to Hugging Face. That would be a separate, deliberate step through `publish_safe.py`, under
  CC BY-SA (see Decisions).
- Editions not on helloAO (see `make aligned-bible`'s limits in `bibles/README.md`).
