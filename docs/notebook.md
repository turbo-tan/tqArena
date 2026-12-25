# Notebooks

A Jupyter-like notebook inside tqArena where every cell has its own chat. Write Python yourself, or type what the
cell should do and let your local model write it: it sees the notebook so far and proposes code for that cell, you
review the change, accept it, and it runs.

## Open it

**Notebooks** in the sidebar, or `http://127.0.0.1:<port>/notebook`. The page starts with the list: **New notebook**, **Import**, and
**Open the sales example**. The first visit makes one demo notebook, "Demo: sales by region" (table, groupby, bar chart).
Deleting it does not bring it back. The notebook you opened stays open when the page reloads.

## Sales reports

**Open the sales example**, or **Import, Sales table** for your own CSV: UTF-8, up to 90,000 bytes, with the headers
`region,units,price`. Region names must be nonblank and at most 80 characters. Units and prices must be finite decimal numbers
with up to six decimal places and absolute values up to a trillion.

Look at the Python cells, press **Run all**, then choose **Export PDF** in the notebook menu.
The input is embedded as hex data in the notebook. Treat saved notebooks
as containing the full CSV including unused columns. The PDF shows revenue
by region, the top twelve bars, calculation and a source checksum. Model names are in it only when "Name the models in the
PDF" is ticked. No model is needed for the report. You can add an image cell with the local image helper before export.
**Export PDF** uses the last saved results. Run edited cells first.

## Cells

- Two kinds: **code** (Python) and **text** (Markdown). Change it under More, "Change to text" or "Change to code".
- Under every cell: **Run** (for text **Edit** and **Done**), **Ask**, and **More** with move, add below, clear and delete.
- Shift+Enter runs the cell. Tab indents code; press Escape to leave the field with the keyboard.
- Results show inline: printed text, DataFrames as tables, matplotlib figures as PNG, other rich output as text. An error
  shows its message, **Ask the model to fix it**, and the traceback under Details.
- **Run all** runs the code cells from top to bottom and stops at the first error.
- A request in plain words in a code cell ("show the top 50 stocks") is not run. The cell says "This is a request, not Python
  code." and offers **Write the code**, which sends the same words to your model and shows its code as a proposal, and **Run it
  as Python anyway**. Python with a typing mistake still gives the normal error; no model is asked to tell them apart.

## Running, Stop, Turn off

One IPython kernel per open notebook (`jupyter_client` + `ipykernel`, a subprocess on this machine, same Python as
Arena). It starts at the first run, keeps variables between cells, and stops after 30 minutes without a run
(`TQ_ARENA_NOTEBOOK_IDLE`, seconds). A run that takes longer than 600 s (`TQ_ARENA_NOTEBOOK_TIMEOUT`) is interrupted.
The state is one word: **Ready**, **Running** or **Stopped**. **Stop** is in sight while a cell runs, and also works while
Python is still starting. **Restart** (forgets all variables) and **Turn off** (frees the memory) are in the notebook menu.
The working directory is `<data dir>/notebooks/<notebook id>/`, so relative file writes land there. Environment variables whose names contain
KEY, TOKEN, SECRET, PASSWORD, CREDENTIAL or COOKIE, and every `TQ_ARENA_*` variable, are not passed to the kernel.

Installed with Arena: pandas, matplotlib. Plotly is not installed and its interactive charts are not rendered yet.

## Ask

**Ask** opens one field under the cell, "Change this cell or explain it":

- **Change** (in an empty cell: **Write it**): type what the cell should do ("revenue per product as a horizontal bar chart"). Arena sends the model:
  a system prompt (reply with one Python code block for this cell, use existing variables, prefer pandas +
  matplotlib), the earlier cells (code + a short text summary of each output: printed text, the DataFrame text view,
  "[chart image]", errors), the kernel's variables (name, type, DataFrame shape / columns / dtypes / first rows),
  this cell's current code, the last few questions and answers of this cell, and your request. Images and HTML are never sent.
- **Explain**: what the cell does and what its output means. An explanation never offers code to run.
- **Ask the model to fix it** (at an error): sends the traceback and asks for corrected code.

New code is shown as a proposal, line by line against the current code: **Use and run**, **Use this code** (edit first), or
**Discard**. Code from a model never runs before you choose it. "Questions and answers" keeps the earlier ones; "Show this
change" brings an older proposal back.

The model is chosen in the notebook menu under **Model for Ask**: any configured **local** engine (tqserve, llama.cpp, vLLM, ...). Cloud kinds (`anthropic`, `openai-api`, `codex`) and
non-local addresses are refused, with the same rule as Documents (`documents.local_engine_reason`).

When the chosen model does not answer, tqArena looks once which other local connections answer now and offers them (**Use NAME
instead**, which also makes it the notebook's model) next to **Try again**. Your request stays, and the model never changes by itself.

## Pictures and PDF reports

Two helpers are defined in every kernel (no import), and the cell chat's system prompt describes them, so a request
like "make a one-page report on lighthouses with a cover picture, as a PDF" gets code that uses them:

- `image(prompt, size="1024x1024", filename=None)` makes a picture on the local image engine (the same engine and
  rules as [generate_image](image-generation.md): config `image_engine`, else the first tqLLM engine; local tqLLM
  engines only), shows it in the cell, saves the full PNG in the notebook's files and returns it (`.path`, `.png`).
  Arena vets the engine and hands it to the kernel before every run; when there is none, `image()` raises the reason
  and other cells run as usual. A picture larger than the 2 MB output cap is shown as a smaller JPEG; the file keeps
  the full PNG.
- `pdf(*items, title=None, filename="report.pdf")` writes a PDF from the items in order (markdown text, `image()`
  results, image file paths, PNG bytes, matplotlib figures, DataFrames) into the notebook's files and shows a download
  link. Example: `cover = image("a lighthouse at dawn"); pdf(cover, "## Summary\n\n- point", title="Lighthouses")`.
- **Export PDF** (notebook menu) writes the whole notebook as `<notebook name>.pdf`: markdown cells, printed text,
  table text, charts and pictures, errors as one line; code is left out (`include_code: true` in the API keeps it).
  Interactive / SVG charts appear as a placeholder line.
- **Files** (under the title, once there are any) lists the notebook's folder (`<data dir>/notebooks/<notebook id>/`) with download
  links: pictures, PDFs and anything the cells wrote there. Files are always served as downloads (`attachment`,
  `nosniff`), by plain name only (no paths, no dot files).

PDFs are laid out with fpdf2 (`tq_arena/notebook_pdf.py`) in matplotlib's bundled DejaVu fonts, so any Unicode text
renders. Tests: `tests/test_notebook_report.py` (fixture engine picture, PDF text and image checked with pypdf).

## Import and export

**Export notebook** (notebook menu) downloads nbformat v4.5 (outputs included). Each cell's chat travels in
`cell.metadata.tqarena.chat`; the notebook name and model in `metadata.tqarena`. **Import, Notebook** accepts nbformat 4
files from Jupyter too (raw cells become markdown; unknown output types are dropped; 20 MB limit). Imported HTML
outputs are sanitised like every other output.

## Storage

DuckDB through the `NotebookStore` mixin (`tq_arena/notebook_store.py`): tables `notebooks` and `notebook_cells`
(source, kind, position, outputs, execution count, status, chat). Outputs are capped: 64K characters per text
output, 2 MB per image, 4 MB per cell; up to 50 chat messages per cell.

## Security

Running a cell is **running code on the Arena host as the Arena user**. It is not a sandbox (unlike the isolated
Python of `/api/code/executions`, which runs in a locked-down container).

- Every `/api/notebooks*` route needs the **owner**. With a credential vault (production, `--production`), that is the
  owner session cookie plus the CSRF header on every write; no session -> 401, no CSRF -> 403.
- Team accounts (members, viewers) get 403 on every notebook route and page. Inference keys (`/v1/*`) and agent keys
  (`/agent/*`) never reach these routes, and no agent tool or Loom verb calls them.
- Development mode without a vault has no login, so notebook routes answer only when both the client address and
  the `Host` header are loopback (127.0.0.1, ::1, localhost). A LAN instance started with `--allow-unauthenticated`
  cannot execute notebook code; a DNS-rebinding page is refused by the Host check.
- `--no-login` gives every request without a session the owner's session. For notebooks that synthesized owner
  gets the same loopback rule (client and `Host` on this machine); a browser elsewhere on the LAN must sign in with
  the owner password first, or the owner sets `TQ_ARENA_NOTEBOOK_REMOTE=1` to allow it (then anyone who can reach
  that Arena can run code on the host).
- Kernel output can contain HTML. The page sanitises it with the vendored DOMPurify (no scripts, styles or forms).
- Notebook context goes only to local engines (above). The model's answer is data: it becomes a proposal you review.

## API (owner only)

| Route | Purpose |
|---|---|
| `GET /notebook` | Page |
| `GET /api/notebooks` | List (seeds the demo once) + local engines |
| `POST /api/notebooks` `{name}` | Create (one empty code cell) |
| `POST /api/notebooks/import` `{notebook, name?}` | Import nbformat 4 |
| `GET / PATCH / DELETE /api/notebooks/{nid}` | Read (with kernel state) / rename, set `engine_id` / delete (stops the kernel) |
| `GET /api/notebooks/{nid}/export` | nbformat 4.5 download |
| `POST /api/notebooks/{nid}/cells` `{kind, source, index?}` | Add a cell |
| `PATCH /api/notebooks/{nid}/cells/{cid}` `{source?, kind?, index?, clear_outputs?, clear_chat?}` | Edit / move |
| `DELETE /api/notebooks/{nid}/cells/{cid}` | Delete a cell |
| `POST /api/notebooks/{nid}/cells/{cid}/run` `{source?, as_python?}` | Save (optional) and run; returns the cell and kernel state. A request in plain words gets the status `request` and does not run, except with `as_python: true` |
| `POST /api/notebooks/{nid}/cells/{cid}/ask` `{text, mode: ask, explain or fix, engine_id?}` | Ask; returns `reply`, `code` (or null), `chat`. No answer from the model: 502 with `detail.message` and `detail.others` (`id`, `name` of local connections that answer) |
| `GET /api/notebooks/{nid}/kernel`, `POST .../kernel/{start, interrupt, restart, shutdown}` | Kernel control |
| `POST /api/notebooks/{nid}/pdf` `{include_code?}` | Export the notebook as a PDF file; returns `name`, `size`, `url` |
| `GET /api/notebooks/{nid}/files`, `GET .../files/{name}` | List the notebook's files / download one |

## Not done yet

- Streaming output while a cell runs (the run returns when the cell finishes; Stop works meanwhile).
- Plotly / interactive widgets (needs plotly.js vendored and a sandboxed frame), `input()`.
- Autocomplete, syntax highlighting in the editor, cell-level undo history.
- Integration with tqChat or Rooms (sending a notebook to a Room, agents editing cells).
