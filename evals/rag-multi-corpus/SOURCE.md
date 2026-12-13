# RAG-Multi-Corpus evaluation subset

Questions and expected source documents for the Ruvie retrieval evaluation. The
data is synthetic; the enterprises are fictional.

## Source

- Repository: https://github.com/udayallu/RAG-Multi-Corpus
- Commit: `39071af3f4dd25e59f5c59a6f9b6e8e99cd643b3` (2025-12-22)
- License: MIT, copied unchanged to [LICENSE](LICENSE)
- Copied on: 2026-12-13

## Files

| File | Origin | Changes |
|---|---|---|
| `LICENSE` | `LICENSE` | None |
| `queries.csv` | `datasets/Dataset categories - queries_01122025.csv` | Filtered and `query_id` added, see below |

The documents are not stored here. Upload them by hand from the source repository:
`datasets/Cendara University/<format>/` and `datasets/CloudWay-24/<format>/`, where
`<format>` is `md`, `pdf`, `docx` or `pptx`. Every document exists in all four formats
under the same file name. The `html/` folders are not used: Ruvie reads HTML as plain
text.

## queries.csv

Columns: `query_id`, `Enterprise Name`, `Query Type`, `Query`, `Supporting Facts`.

- Kept only rows whose `Enterprise Name` is `Cendara University` (187) or
  `Cloudway 24` (164): 351 of 1252 rows. The source README states 786 queries; the
  CSV at this commit has 1252.
- `query_id` is the row's 1-based position among the data rows of the source CSV,
  so it stays stable if the subset changes.
- Other columns are unchanged. Line endings are LF, encoding UTF-8.
- `Supporting Facts` is a JSON array of `{"filename": ..., "text": ...}`. Every
  `filename` ends in `.md`; `text` is the passage that answers the question.
  257 queries cite one document, 94 cite two to six.

## Matching rules for the evaluation script

- Ruvie citations show the document title, not the file name. Upload every document
  with its title set to the file name without the extension, whatever its format.
- Compare the `filename` stem with the citation title after trimming whitespace,
  treating underscores as spaces and ignoring case, so `financial_aid` and
  `Financial Aid` match. The
  source file ` Fine-Dining Menus.<ext>` (CloudWay 24) has a leading space that the
  CSV omits; it is cited by 5 queries.
- `Enterprise Name` `Cloudway 24` corresponds to the source folder `CloudWay-24`.
- `Query Type` has the seven documented categories (Descriptive, Analytical,
  Comparative, Boolean, Temporal, Procedural, Open-Ended) plus four single-row
  values in CloudWay 24: `Eligibility`, `Eligibility Inquiry`, `Safety`,
  `Supporting`. Report those four as "Other".

## Cloning the source on Windows

At this commit five files named `ASK Zia – Your 24:7 Banking Assistant.*` (ZX Bank)
contain `:`, which Windows forbids, so a plain clone fails at checkout. Skip them with
a sparse checkout; `core.protectNTFS` stays off only in that clone:

```powershell
git clone --no-checkout https://github.com/udayallu/RAG-Multi-Corpus
git -C RAG-Multi-Corpus config core.protectNTFS false
git -C RAG-Multi-Corpus sparse-checkout set --no-cone '/*' '!*24:7*'
git -C RAG-Multi-Corpus checkout 39071af3f4dd25e59f5c59a6f9b6e8e99cd643b3
```
