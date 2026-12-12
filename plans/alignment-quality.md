# Plan: alignment completeness and accuracy

Started 2026-12-12. Status: proposal, nothing built yet.

**Goal:** link more of each translation to the Hebrew/Greek (completeness) without losing precision (accuracy).
**Rule for every step:** measure first, then change. Every change is A/B-tested on gold and adopted only on a WIN, by
`pipeline/scripts/tools/measure_flag.py`'s rule: F1 rises by at least min-gain, exact_span rises, and precision drops no
more than the limit. Fixes that only help scoring stay on the benchmark side (CLAUDE.md).

## 1. Where we are (evidence)

### Completeness, measured 2026-12-11/12 on locally built aligned Bibles

Measured as target `\w` tokens inside a `zaln` milestone, from `bibles/<edition>/usj-aligned/`. The script is in the
session scratchpad and should be moved into `pipeline/scripts/tools/` (step 0).

| Edition | Tokens | Aligned | OT | NT | Unaligned: top-25 word types' share | Distinct unaligned types |
|---|---|---|---|---|---|---|
| mya_ojv | 1,394,657 | 36.1% | 37.2% | 32.6% | 47.0% | 1,809 |
| HAUBIB | 735,380 | 40.3% | 41.4% | 36.5% | 51.4% | 6,425 |
| cmn_cbs | 909,785 | 49.8% | 51.7% | 43.1% | 46.9% | 2,804 |
| cmn_cu1 | 921,026 | 50.8% | 52.3% | 45.2% | 53.7% | 2,383 |
| kor_old | 461,542 | 56.6% | 57.5% | 52.8% | 24.4% | 26,685 |

What the table shows:
- **The NT is 4–9 points lower than the OT in every edition.** The cause is not known.
- **Pronouns go unlinked in every language:**
  - cmn: 我 你 他
  - kor: 내가 나를 너희 그
  - hau: ya su shi ta
  - mya: သူ ငါ သင်
- **Function words and particles are the rest of the top of the list:** cmn 的 了, mya သည် ကို, hau da a.
- **Real content words are missed too.** John 1:17–18 in cmn_cbs leaves 颁布 "was given", 借着 "through", 因为 "because" and
  显明 "made known" unlinked.
- **Spaceless scripts are cut into small pieces.** cmn tokens are 100% single characters (tokenizer v2 splits Han per
  character, `usj_source.py:241`), so 们 alone is 20k unaligned tokens: the second half of 我们/他们. mya is cut per syllable,
  and many top unaligned mya tokens are word fragments (အ, တော်, ကြ).
- **Korean's unaligned words are spread over many types:** top-25 = 24% of unaligned, 26,685 types. Eojeol tokens (word +
  particle) are sparse, so eflomal sees most of them too rarely.

The aligned share is not a precision measure. Some function words should stay unlinked. Clear's gold leaves articles and
`de`/`se` unclaimed, and that convention is described in `docs/benchmark.md`.

### Accuracy on gold (from the repo, not re-run here)

- **Whole chain, content-word link F1** (`config/gold_fold_rules.json`, 2026-11-23, stem/fold):
  - eng NT .524/.569
  - hin OT .508/.522
  - fra NT .873/.780
  - arb OT .884/.883
- **eflomal alone, 2026-09-27:** recall is the weak side.
  - eng: P .871, R .490
  - hin: P .805, R .416
- **Two-run agreement** (`run_agreement.py`, Kuni Ruth): links both runs share have precision 0.706; links only one run has,
  0.232.

### Weaknesses already documented

- **Function-word slot leak:** eflomal's non-content source tokens take 50.6% of the slots it fills. The doc lists this as
  "largest, currently unprotected" (`docs/history/pipeline-overview.md:829`).
- **`hi_conf` mis-ranks:** a hi_conf link with no agreement is 41–59% precise, worse than a non-hi_conf link with agreement
  (70–72%) (pipeline-overview "Known limitation").
- **Scattered spans:** about 20 points worse on token precision (`docs/compact-alignments.md`).
- **Target morphology:** `target-morphology` boundary recall is 0.01–0.14.
- **No gold for Korean or Burmese.** cmn has one, sword ChiUns (257k links), on a Union Version text.

### Already tried (don't redo without new evidence)

- **Retired or off:**
  - cross_lang_prior: no signal
  - SimAlign/LaBSE: retired
  - possessive_bound: not admitted
  - D3 subject pronoun: rejected (read why before step 3)
  - fra fertility priors: loss
- **Adopted:**
  - pool_priors
  - nt_bridge (LXX)
  - repeat_repair
  - some small_word_reattach rules
  - function_rule
  - fertility priors for eng, hin and spa
- **LLM gap-fill/verify** (`docs/history/llm-experiment.md`): verify raised hin precision 61.6→94.5% (Matthew only) and fra
  44.9→66.2%. It is opt-in and not used by the chain.

## 2. Proposed work, in order

### Step 0: a completeness and accuracy dashboard (do first, small)

- Move the coverage script into `pipeline/scripts/tools/` and run it on every built edition.
  - Report: aligned share, OT/NT, content vs function tokens (using `function_classes`), top unaligned types, and source-word
    coverage.
- Fix one baseline set: gold languages eng, hin, fra, arb, spa, cmn, fin, plus kor/mya/hau for completeness only.
  - Record scores with the spine sha and text sha, because eflomal drifts about 1% between runs. Use the mean of two runs.
- **Why:** each later step needs a before/after number, and the NT/OT gap needs explaining before it can be fixed.

### Step 1: align spaceless scripts on words, publish on tokenizer positions

- Segment cmn (and jpn, mya, and any of the 8 affected languages) into words before eflomal, gloss and gapfill.
  - Candidate segmenters: jieba or pkuseg for Han, a dictionary syllable-merge for Myanmar.
- Map each link back to tokenizer v2 positions, so the published convention and `TOKENIZER_VERSION` do not change.
- Expected gain: Han characters are mostly not words, so aligning per character splits evidence for 我们, 颁布, 因为.
- Test on cmn gold (sword ChiUns). There is no gold for mya, so judge mya by completeness plus a hand check of 200 links.
- Risk: a new vendored dependency (pin it in `config/PROVENANCE.txt`), and segmenter errors on names.

### Step 2: protect content slots from function words (the documented "largest" leak)

- Close the leak recorded in pipeline-overview #829: stop non-content source tokens from taking slots that content links need.
  The protections #2 and #4 already help (+1.3–3.1 token precision). Extend them to eflomal's own output, not only gapfill.
- Measure on eng, hin and fra, the languages where light lexemes land on stopwords 55.7/76.0/62.2% of the time.

### Step 3: pronouns ↔ verb person (completeness across all languages)

- Hebrew and Greek usually mark the subject on the verb. The translation's free pronoun (我, ya, 내가) then has no source word
  of its own, and gold conventions differ on whether to link it to the verb.
- First read why D3 "subject pronoun" was rejected and what each gold does with these pronouns. Then decide one of:
  - (a) link the pronoun to the verb's person part on the parts spine, or
  - (b) record the pronoun as "implicit subject" with a separate `method`, so it does not count as a link.
- Only (b) is safe without gold support.

### Step 4: agglutinative targets (Korean first)

- Strip particles from eojeol (내가 → 나 + 가) for alignment only, and map back as in step 1.
  - `target_morph` boundary recall (0.01–0.14) is too low to rely on, so use a rule list of Korean particles, or a pinned
    analyser.
- Korean has no gold. Options: build a small gold from a Door43 Korean aligned resource, if one exists (not checked), or
  hand-align about 300 verses.

### Step 5: use run agreement and fix hi_conf ranking (accuracy)

- Run eflomal 3–5 times. Keep the union for recall, but score each link by how many runs agree, since agreement predicts
  precision 0.706 vs 0.232.
- Feed that score into `contest_rule.json` in place of the mis-ranking `hi_conf`.
- Cost: 3–5× eflomal time per language.

### Step 6: explain the NT gap

- Break NT unaligned tokens by part of speech and by Greek source category (article, particle, δέ/καί, participle).
- The cause decides the fix. It may also be a gold-convention matter, not an error.

### Later, separately decided: LLM verify as an opt-in channel

- The verify results are strong but small-sample and cost money. A `method=llm` channel would need a decision under
  `docs/publishing-principles.md` (provenance, licence of model output) before any publishing.
- It stays outside the chain (CLAUDE.md).

## 3. Open questions

1. Which counts more for the Door43 output: completeness (more words linked) or precision? Step 3's choice depends on it.
2. Can new dependencies be vendored (jieba/pkuseg, a Korean analyser)?
3. Is there gold for Korean or Chinese newer translations, e.g. Door43 aligned resources?

## 4. Housekeeping found while surveying

`CLAUDE.md` still points to `advanced-docs/` and `roadmap.md`. Commit 861f79b (2026-12-08) moved them to `docs/` and
`docs/history/`.
