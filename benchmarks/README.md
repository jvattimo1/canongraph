# CanonGraph benchmark

```bash
pip install -e '.[onnx,docs,pdf]'            # Python 3.10+
python benchmarks/run.py --fetch-models      # first time only: downloads the two search models
python benchmarks/run.py                     # about 60 files and 120 questions; about 2 minutes
python benchmarks/run.py --size 1500         # adds 1,500 filler files, for speed at scale; about 5 minutes
python benchmarks/run.py --size 6000         # adds 6,000 filler files, about 2 million tokens in all
```

No model subscription, no network after the first line above has run once, and no real data. It
makes an invented project in a temporary folder, imports it, asks the questions through the same
tools an AI app calls (`search`, `read`, `run_script`), prints the table and writes
`results.json`. `~/.canongraph` and the app are not touched. `--keep` leaves the files to look at.

## The project and the questions

"Project Teasel" is a buyer's review of an invented refrigerated haulier: PDF (one page a scan),
Word (a tracked change, a footnote, tables), Excel (Actual/Budget headings, thousands, totals),
PowerPoint (notes, tables, a chart), CSV, e-mail with an attachment, Markdown, web pages, four call
transcripts, one German note, two versions of a plan and two sources that disagree on headcount.
`corpus.py` writes it from a fixed seed.

`questions.json` has 120 questions of ten kinds, half marked `dev` and half `held`. Tune on `dev`
if you must; never on `held`, which is what the printed table shows. The held-out questions were
written before any search had been run on the project.

## What is measured

| Figure | How it is decided |
|---|---|
| Right passage in the first 1 / 3 / 5 / 10 | A numbered result from the right document whose full passage holds the expected words. For two-document questions, both. |
| Answer anywhere in the first reply | One line of the reply (a result or a table row under the results) holds the words, or a result's full passage does. |
| Counts, totals, lists | `run_script` returns exactly the expected number, or exactly the expected set of documents. |
| Citation opens | The document and place that search printed, given to `read`, show the words. |
| No answer in the documents | Passes if the reply says nothing was found, or names the asked-for word (`word` in the key) as standing in no document. Where every word stands somewhere (a rent, and a depot without one), it fails: nothing tells the AI app. The same line also appears on some questions that do have an answer in other words; the full report counts them. |
| Older version came first | For "latest version" questions, a passage with the superseded value ranked above the current one. |
| Facts kept | The expected words are in the text `read` returns for that document. |
| Same question five times | Twenty questions, identical result list each time. |
| Keyword search | BM25 over the same passages, case folded, common words dropped, plural `s` removed. Spreadsheets and CSVs are also given to it row by row. |

## What this does not show

- **The authors of CanonGraph wrote the files and the questions.** Treat the figures as a check that
  behaviour holds up, not as the recall you will get. Many questions share words with their answer,
  which is why plain keyword search also does well.
- **No AI app writes an answer here.** Finding the passage is not the same as answering correctly.
- **The scripts for counts and lists are ours.** They show that `run_script` computes exactly, not
  that an AI app writes the right script.
- **Not tested:** the graph (`map`; automatic reading of facts is off), saved notes, `what_changed`,
  recording and transcription, the desktop app itself.
- **The files are small and clean.** Real decks, scans and contracts import far more slowly and
  lose more. The filler files are short text notes, so `--size` measures search over many files,
  not real import speed.
- A CSV has no page or line to cite, so its citation check reads the whole file and is easy.
- Timings depend on the machine and what else it is doing. Everything else is the same each run.
- macOS is what is supported. The scanned page needs the OCR helper, built on first run with
  `swiftc` (Xcode command line tools).

## Adding your own questions

Add a line to `questions.json`. A ranked question names the document and words to find:

```json
{"id": "q121", "set": "dev", "kind": "fact", "q": "What is the rent on the Hull depot?",
 "doc": "Hull depot lease.pdf", "place": "p.3", "find": ["412,500"]}
```

Every string in `find` must be present; `a|b` accepts either; commas in numbers are ignored.
`needs` (a list of `doc`/`place`/`find`) is for two documents, `stale` names the superseded value.
A `count` or `mentions` question has `script` and `expect`. `place` is for people reading the file
and is not scored. The run stops if the named document does not say what you expect. To add a file,
add it in `corpus.py`.
