# Plan: convert aligned USJ to verseObjects (usfm-js format)

Status: draft, started 2026-12-11. Branch: `experimenting`.

## Goal

Turn the aligned USJ we produce (first case: `bibles/cmn_cu1/usj-aligned/<NN>-<BOOK>.json`) into the verseObjects JSON that
`usfm-js` produces from Door43-style aligned USFM, so tools built on usfm-js (translationCore-style apps, the checking tool)
can read our alignments without changes.

## The two formats (as observed 2026-12-11)

### Aligned USJ (input)

- **Generic USJ** is the JSON form of USFM/USX from the USFM technical committee (`type: "USJ"`, `version: "3.0"`, a
  `content` tree of `book` / `chapter` / `para` / `verse` / `char` / `ms` nodes). There is no copy of the USJ spec in this
  repo. The repo only describes its role: `advanced-docs/architecture.md` § "Canonical internal format: USJ",
  `advanced-docs/aligner-plan.md` § 1. The spec lives with the USFM/USX docs (docs.usfm.bible, GitHub `usfm-bible/tcdocs`).
  I have not checked those links in this session.
- **Our aligned variant** is documented only in the docstring of `pipeline/scripts/tools/compact_to_aligned_usj.py`, and
  `docs/data-structures.md` (~line 545) notes that `usfmtc` turns `\zaln-s`/`\zaln-e` into `{"type":"ms"}` and `\w` into
  `{"type":"char"}`. Shape, from `56-TIT.json`:
  - every target token is `{"type":"char","marker":"w","content":["神"],"x-occurrence":"1","x-occurrences":"2"}`;
  - an aligned run is **flat**: `{"type":"ms","marker":"zaln-s", ...attrs}` + its `w` nodes + `{"type":"ms","marker":"zaln-e"}`.
    A run aligned to N source words opens N `zaln-s` and closes with N `zaln-e`;
  - `zaln-s` attributes: `x-strong` (`G2316`), `x-lemma`, `x-occurrence`, `x-occurrences`, `x-content` (Greek/Hebrew
    surface), plus our own `x-lexeme` (`grc:2316`), `x-gloss`, `x-key` (MACULA token id), `x-method` (`eflomal`, …);
  - punctuation and unaligned text stay plain strings; unaligned tokens are bare `w` nodes;
  - chapters whose text changed since alignment are written without alignment (see `usj-aligned/_report.json`).

### verseObjects (output)

Documented in `/Users/blm0/Development/Electron/usfm-js/verseObjects.md` and its `README.md` ("JSON Output Shape").
Reference examples: `usfm-js/__tests__/resources/*.aligned.{usfm,json}` (e.g. `acts_1_4.aligned.json`).
- File: `{ "headers": [...], "chapters": { "1": { "1": { "verseObjects": [...] } } } }`.
- Word: `{ "type":"word", "tag":"w", "text":"When", "occurrence":"1", "occurrences":"1" }`.
- Alignment is **nested**, not flat: `{ "type":"milestone", "tag":"zaln", "strong":"G25320", "lemma":"καί",
  "morph":"Gr,CC,,,,,,,,", "occurrence":"1", "occurrences":"1", "content":"καὶ", "endTag":"zaln-e\\*", "children":[...] }`.
  Several source words for one run are milestones nested inside each other.
- Space and punctuation between words: `{ "type":"text", "text":" " }`. Attributes drop the `x-` prefix for the known ones
  (`strong`, `lemma`, `morph`, `occurrence`, `occurrences`, `content`). Others are kept under their own name.

## Differences to resolve

| Topic | Our USJ | Door43 / usfm-js examples | Decision needed |
|---|---|---|---|
| Structure | flat `zaln-s` … `zaln-e` | nested `children` | Rebuild a tree. Mechanical, but must handle multi-source runs and an unbalanced run (report it, never guess) |
| Strong's | `G2316`, `H430` | `G25320` (Greek: 4 digits + 0), Hebrew `H0430`, with prefixes like `b:` | **Decided 2026-12-11: Door43 form, taken from the matching UGNT/UHB word** (step 2b) |
| Morph | none in the USJ | `Gr,CC,,,,,,,,`, `Gr,V,PPM,NMS,` (unfoldingWord UGNT/UHB codes) | **Decided 2026-12-11: take `x-morph` from the matching UGNT/UHB word** (step 2b) |
| Our extra attributes | `x-lexeme`, `x-gloss`, `x-key`, `x-method`, `x-alignment` | not used by tools | **Decided 2026-12-11: keep them.** usfm-js passes unknown attributes through |
| Spaces | Chinese has none; tokens are adjacent | `text` nodes with `" "` | Emit text nodes only where the source text has them. Never invent spaces for spaceless scripts |
| Headings, paragraphs | `para` nodes (`s1`, `p`) | `paragraph`/section objects, or `headers` | Follow what usfm-js produces for the same USFM |
| Unaligned chapters | plain text | plain words | Pass through as words or text and count them in a report |
| Verse bridges, `\v 50-51` | `verse.number` = `"50-51"` | key `"50-51"` | Keep as usfm-js does |

## Approach options

**A. Go through USFM and let usfm-js do the conversion (recommended to try first).**
Aligned USJ → aligned USFM (`usfmtc` can write USFM from USJ; it is already a dependency) → `usfm.toJSON()` in Node
(the repo already has a Node edge, `pipeline/pkf2usfm/`). The output is usfm-js's format by definition, and we also get
aligned USFM, which Door43 tools read directly. Risks: the extra hop, and whether `usfmtc` writes our `x-` attributes
and spaceless text faithfully. Step 2 checks that.

**B. Convert directly in Python** (USJ tree → verseObjects). No Node, full control over the attribute mapping. But it
re-implements usfm-js's rules (whitespace, `endTag`, paragraph objects), and every rule we get wrong is a silent mismatch.

Recommendation: A, with a check that is the same for either: round-trip the result through `usfm.toUSFM()` and compare.
Fall back to B only if step 2 shows `usfmtc` loses information.

## Steps

1. ~~**Settle the decisions**~~ Done 2026-12-11 (see the table): source words remapped to UGNT/UHB (giving Door43 Strong's
   and morph), extra attributes kept.
2. **Spike on one book (`56-TIT.json`).** USJ → USFM with `usfmtc`. Check that every `zaln-s` attribute and every token
   survives and that start and end markers balance. Then `usfm.toJSON()`, and compare with `acts_1_4.aligned.json` by eye.
   Needs `npm i` in `usfm-js` first (its `node_modules` is not installed). Independent of 2b.
2b. **Remap the source words to UGNT and UHB** (decided 2026-12-11, replaces mapping MACULA morphology ourselves). Each alignment's
   Greek or Hebrew side becomes the matching word of unfoldingWord's own originals, so `strong`, `lemma`, `x-morph`, `content`,
   `occurrence` and `occurrences` come straight from them, as in every Door43 alignment. The originals are downloaded to
   `bibles/original_languages/` (UGNT v0.34, UHB v3.0.0, CC BY-SA 4.0, pinned in its `SOURCE.json`). Proposed module:
   `pipeline/lexeme_aligner/uw_originals.py`: MACULA word id (`x-key`) → UGNT/UHB word (+ for Hebrew, which part of it).
   Measured 2026-12-11 (spine vs v0.34/v3.0.0, same verse numbering in all three books checked):
   - **Greek:** TIT 658 MACULA words vs 659 UGNT, JHN 15,643 vs 15,626. 99.2% (TIT) and 98.7% (JHN) of MACULA words find
     their Strong's number in the same UGNT verse, and 799 of 879 JHN verses have the same word count. The texts differ
     (Nestle 1904 vs UGNT), so match per verse as a sequence alignment on (Strong's number, lemma, surface), not by position.
   - **Hebrew:** RUT 2,026 MACULA words vs 1,294 UHB words: MACULA splits prefixes and suffixes into their own words
     (בְּ + רֵאשִׁ֖ית), while UHB keeps one word with joined parts (`בְּ⁠רֵאשִׁ֖ית`, `strong="b:H7225"`, `x-morph="He,R:Ncfsa"`,
     parts separated by U+2060 in the text, `:` in strong and morph). So match MACULA words to UHB word **parts**. Several
     MACULA words can then point to one UHB word, and the milestone is the whole UHB word, as Door43 aligns it.
   - Rules to settle in the spike: a link to only the prefix of a UHB word; two MACULA links landing on one UHB word
     (merge into one milestone); MACULA words with no UHB match (keep the MACULA attributes and mark `x-uw="unmatched"`,
     never guess); `occurrence`/`occurrences` counted on UHB/UGNT surfaces within the verse, as Door43 does.
   - Report per book: words matched exactly, matched by Strong's only, unmatched. Set the acceptable rate with the user.
   - **Licence:** UGNT and UHB are CC BY-SA 4.0, so verseObjects that carry their lemma, morph and text are ShareAlike
     (our alignments are CC BY 4.0). Fine for local use. Publishing them would need a CC BY-SA licence and attribution.
3. **Write the converter**, proposed `pipeline/scripts/tools/usj_to_verseobjects.py` (with a small Node helper for the
   usfm-js call): input folder of aligned USJ, output `<out>/<BOOK>.json` (verseObjects) and `<out>/<BOOK>.usfm`, plus
   `_report.json` (verses, milestones, unaligned chapters, anything skipped).
4. **Checks.** Each one must pass before the converter counts as done:
   - every target token in the USJ appears once, in order, in the verseObjects;
   - every `zaln-s` becomes one milestone, with the same attributes;
   - the alignment count per verse equals `usj-aligned/_report.json`;
   - `usfm.toUSFM(json)` → `toJSON` again gives the same JSON;
   - a test on a small fixture (one verse with a multi-source run, one unaligned verse, one bridge).
5. **Run on all of `cmn_cu1`**, write `bibles/cmn_cu1/verseobjects/`, and add a line to `dataset/README.md` or a
   `bibles/README.md`.
6. **Document the aligned-USJ shape properly**, a short section in `docs/data-structures.md`, so the docstring is no longer
   the only description.

## Out of scope

- Publishing verseObjects to Hugging Face (a separate, deliberate step through `publish_safe.py`, if wanted).
- Other languages. `cmn_cu1` is the only aligned USJ that exists today. Any other helloAO edition can now be made with
  `make aligned-bible EDITION=<id>` (`pipeline/scripts/tools/make_aligned_bible.py`, added 2026-12-11).
