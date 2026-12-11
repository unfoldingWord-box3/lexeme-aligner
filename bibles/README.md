# bibles/: aligned Bibles, one folder per edition

Each folder holds one published edition's text, its published word alignments, and the two combined as **aligned USJ**:
the edition's USJ with every word wrapped in a `w` node and every aligned run of words wrapped in `zaln-s` / `zaln-e`
milestones that name the Greek or Hebrew word (Strong's, lemma, surface, MACULA lexeme, gloss, alignment method).
This is the same shape `usfmtc` gives Door43-style aligned USFM.

## Make or update one

```bash
make aligned-bible EDITION=cmn_cu1                 # download everything, build bibles/cmn_cu1/usj-aligned/
make aligned-bible EDITION=cmn_cu1 NO_REALIGN=1    # quicker: chapters whose text changed since publishing stay unaligned
make aligned-bible EDITION=cmn_cu1 OFFLINE=1       # rebuild from the files already downloaded
```

Edition ids are in `dataset/available_books.csv`. For now only editions whose text comes from bible.helloao.org work
(the `Provider` column of `dataset/available_books.xlsx`). The script stops with a message for any other.
It needs the spine the alignments were built on (`lexeme-aligner fetch-inputs --iso <iso>`). It checks this and stops on a mismatch.

The script is `pipeline/scripts/tools/make_aligned_bible.py`. The conversion itself is
`pipeline/scripts/tools/compact_to_aligned_usj.py`.

## What's in a folder

| Path | What it is |
|---|---|
| `complete.json`, `books.json` | The edition's text, from `bible.helloao.org/api/<id>/` |
| `compact-alignments/` | Its published alignments from Hugging Face `bcv-commons/compact-alignments{,-meta,-extra}`, plus the parts of the shared `_index/` they are read with |
| `realign/` | Only when some chapters' text changed since publishing: the text as USJ and the log of the local `lexeme-aligner align-text` run used to fill those chapters. The run itself is in `pipeline/work/aligned-bible/<edition>/run` (git-ignored), because align-text writes nowhere else in the checkout |
| `usj-aligned/<NN>-<BOOK>.json` | **The result**: one aligned USJ file per book |
| `usj-aligned/_report.json` | Per book: verses and words aligned, chapters filled from the re-alignment, chapters left unaligned, problems |
| `copyright.htm` | The text publisher's copyright page from eBible.org (`copr.htm`), when the text is an eBible text. `LICENSE.md` takes the copyright line, licence and any terms for derived works from it |
| `compact-alignments/README.md` | The alignment dataset's own documentation, from Hugging Face |
| `make_aligned_bible.json` | The run record: when, every download's URL and sha256, the spine used, each step's command |
| `manifest.yaml`, `LICENSE.md` | Door43 resource-container manifest (rc0.2, like en_ult's) and credits for the remapped aligned USFM. CC BY-SA 4.0, because UGNT/UHB are. Copied into `uW/remapped_aligned/<edition>/` |

The last step also writes **`uW/remapped_aligned/<edition>/`**: Door43 aligned USFM (`01-GEN.usfm` … `67-REV.usfm`) whose
source words are unfoldingWord's UGNT/UHB words (`pipeline/scripts/tools/usj_to_aligned_usfm.py`), with `_report.json`,
`manifest.yaml`, `LICENSE.md` and a `README.md` that says anaf converted it (followed by the alignment dataset's README). It needs `bibles/original_languages/` (UGNT/UHB). `--text-license "<licence>"` names the
text's licence for `LICENSE.md`; `--no-usfm` skips the USFM.

Links taken from the local re-alignment carry `x-alignment="realigned-<date>"`. Every other link is the published alignment.
A chapter is never aligned with links made for different text: when the text doesn't match, the chapter is either
filled from the re-alignment or left unaligned and listed in `_report.json`.
