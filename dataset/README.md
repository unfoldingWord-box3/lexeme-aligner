# dataset/: which Bibles are available

These files list, for every language, which editions (Bible translations) and which books are **aligned and published**
on Hugging Face under `bcv-commons`. They do not list every Bible that exists in the source catalogs, only the ones
this project has already aligned and published.

Don't edit these files by hand. They are rebuilt from the published manifests (see below).

## Files

| File | What it holds |
|---|---|
| `available_books.xlsx` | For people. **Summary** (languages, editions and books by Testament and by provider), **Languages** (with language family), **Editions** (with provider, OT/NT book counts and the full book list) and **Notes**. |
| `available_books.json` | `{iso: {language, testament, editions: {edition_id: [BOOK, ...]}}}`, books in Bible order (`GEN` … `REV`). |
| `available_books.csv` | One row per edition: `iso, language, edition, testament, n_books, books` (books separated by spaces). |
| `available_books.meta.json` | When the files were built, each manifest read (URL and sha256), language names filled in from other lists, and editions only `part-alignments` lists. |

## Where the data comes from

- **Editions and books:** the `bcv-commons/compact-alignments` manifest, plus any edition that only
  `bcv-commons/part-alignments` lists. Those include the `+llm+<name>` and `+parts` layers, which are extra alignments of an
  edition rather than separate translations.
- **Language name and Testament:** the `bcv-commons/lexeme-alignments` manifest. When it has no name, the name comes from
  the pinned helloAO list (`config/dbt_catalog/helloao-translations.json`), then the eBible list (`config/ebible/translations.csv`).
- **Language family** (spreadsheet only): Glottolog's top-level family for the ISO code, from the Glottolog version
  `pipeline/lexeme_aligner/grambank_fetch.py` pins (CC-BY-4.0). "(isolate)" means Glottolog classes the language as an isolate.
  Codes Glottolog doesn't know are left empty and listed on the Notes sheet and in `available_books.meta.json`.

In `testament`, `NT+OT` means both Testaments. In the JSON, CSV and the spreadsheet's Languages sheet, it is the manifest's
value for the whole language. On the spreadsheet's Editions sheet it is worked out from that edition's own books.

## Rebuilding

```bash
make available-books              # read the live Hugging Face manifests, print what changed, rewrite all four files
make available-books DRY_RUN=1    # print what would change, write nothing
make available-books LOCAL=1      # use the publish/*/manifest.json copies in this repo (no network; may be out of date)
```

The script is `pipeline/scripts/tools/update_available_books.py`. Run it again after a publish to Hugging Face.
The spreadsheet needs `openpyxl`. If the Python that `make` uses doesn't have it, the other three files are still
written and the script prints a warning. Install it with `.venv/bin/pip install openpyxl`.
