---
name: content
description: >-
  Write files with Guaardvark's local LLM: a new document, config or code file from a description, a CSV table of generated rows, a single WordPress page, or a WordPress import CSV of many pages, optionally grounded in the user's indexed documents. Use when the user asks for a spreadsheet or CSV of data, a written file, website pages or blog posts for WordPress, or bulk page generation for a client site.
---

# Written content and data files with Guaardvark (MCP tools)

Everything here runs on the local chat model, so it works on any tier and nothing is sent out. Files land under `data/outputs/` in the checkout and are served read-only over MCP as `guaardvark://outputs/...`.

## Pick the tool

| the user wants | tool | returns |
|---|---|---|
| a table of data as a CSV | `generate_csv` | the file under `csv/<filename>`, its columns and `row_count`. Over 50 rows it starts as a job and returns the job's number at once: say it is running, not written, and point the user at the Studio's Jobs page; the file appears under `csv/` when the job ends |
| one new file from a description | `generate_file` | a file under `data/outputs/files/` |
| a changed version of a file that exists | `codegen` with `input_file` set to its path (the `code` skill) | a new file; the original is left as it was |
| one WordPress page as text | `generate_wordpress_content` | one CSV row: ID, title, HTML content, meta description, keywords, slug. Nothing is written to disk |
| one page that uses the user's own documents | `generate_enhanced_wordpress_content` | JSON `{row, sources}`: seven columns (ID, title, HTML content, excerpt, category, tags, slug) and the files the passages came from |
| many pages in one import file | `generate_bulk_csv` | a `job_id` and the CSV path at once; poll `get_generation_status(batch_id=job_id)` |

## Fields that matter

- `generate_csv`: `filename`, `data_description` (the columns and the kind of rows), `row_count` (default 10). Set `row_count` whenever a number of rows is asked for; a number written only in the description does not count. The model invents the rows from the description: it reads no file and no document.
- `generate_file`: `filename` with its extension, `content_description`. It writes from the description alone and replaces a file of that name. It cannot see an existing file, so never use it to improve or refactor one.
- `generate_wordpress_content`: `client`, `topic`, `row_id`; optional `website`, `word_count`.
- `generate_enhanced_wordpress_content`: `client`, `topic`, `row_id`; optional `primary_service`, `secondary_service`, `industry`, `location`, `target_audience`, `brand_tone`. It searches the whole knowledge base, so check `sources`: two clients' documents in one index can mix.
- `generate_bulk_csv`: `filename`, `quantity` (1 to 5000), `topic`; optional `client`, `website`, `project`, `word_count`. Row N is about "topic - Part N", so one topic gives a numbered series, not forty distinct subjects: for distinct pages, run it per topic or tell the user what they will get. A row that keeps failing is left out, and a job where too few rows succeed fails and leaves no file. The finished status says how many rows the file holds: report that number, not the number asked for.

## Rules

- Generated rows and pages are a model's draft, not data. Say so when the user is about to import a table of "facts" the model invented, and offer `generate_enhanced_wordpress_content` or the `knowledge` skill when the content has to come from their documents.
- A single-page call can run up to the MCP timeout (120 seconds by default). For more than a handful of pages use `generate_bulk_csv` instead of calling the single-page tool in a loop.
- Say where the file is (path and `guaardvark://outputs/...` URI) and how many rows it holds. A started bulk job is not a finished file.
- Nothing here uploads to WordPress. The user imports the CSV themselves.
- To write a large file overnight, use the `schedule` skill (`feature: "csv"` or `"file"`, or `tool: "generate_bulk_csv"`).
