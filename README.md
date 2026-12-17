# fastdata

## Overview
`fastdata` is a FastAPI-based interface for accessing data related to financial and commodity markets. Users with a licensed Bloomberg terminal can interact with their data programmatically via a REST API. Regarding commodity-related data, access to European gas storage and LNG data is provided via GIE.

The Bloomberg functions follow [polars-bloomberg](https://pypi.org/project/polars-bloomberg/): `bdp`, `bdh`, `bdib`, `bsrch` and `bql`, plus `bds` (bulk data) and `bfld` (field search). Results are tables (polars on the server), sent as JSON or as Arrow.

Queries to `fastdata` are easiest with the companion client in [client/](client/), which returns polars DataFrames.

## ⚠️ Disclaimer
This project is intended for educational purposes only. It is designed to run locally on a machine with a valid Bloomberg Terminal installation. This tool does not redistribute any Bloomberg data and does not bypass any licensing restrictions. Use of this software is still subject to Bloomberg’s licensing terms. The author assumes no responsibility for misuse.

## Running the server
The server runs on the Windows machine with the Bloomberg Terminal, and only while you start it.

**Install once** (needs no Python and no administrator rights): in the project folder, run
```powershell
powershell -ExecutionPolicy Bypass -File scripts\install.ps1
```
It installs [uv](https://docs.astral.sh/uv/) if needed, x64 Python 3.12 and the exact package versions from `uv.lock` into `.venv`, creates `.env` from `.env.example`, checks the Bloomberg connection and puts a `fastdata` shortcut on the desktop. Your other Python installations are not touched.

**Start** by double-clicking `fastdata.cmd` (or the shortcut). The server runs in that window; stop it with Ctrl+C or by closing the window. The API documentation is at `http://<server>:8000/`.

**Update** by getting the new code (e.g. `git pull`) and starting again: each start brings `.venv` in line with `uv.lock`.

**Without uv**, with Python 3.12+ (x64 on Windows):
```bash
pip install -r requirements.txt     # exact versions from uv.lock, including blpapi from Bloomberg's index
pip install --no-deps -e .
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Settings come from environment variables or a `.env` file:

| Variable | Default | Meaning |
|---|---|---|
| `GIE_KEY` | – | GIE API key. Without it, the GIE endpoints answer 503. |
| `BLP_HOST`, `BLP_PORT` | `localhost`, `8194` | Where the Terminal's API listens |
| `BLP_TIMEOUT_MS` | `32000` | Longest wait for the next answer from Bloomberg |
| `RECORD_DIR` | – | Save every Bloomberg request and answer as JSON (for tests) |
| `BQL_APP_NAME` | `EXCEL` | Application name sent with BQL requests (see below); empty sends none |

**BQL and `BQL_APP_NAME`:** Bloomberg refuses BQL requests through the API with "User not authorized to use BQL" for accounts that only have BQL in Excel, unless the request names Excel as its application. Like polars-bloomberg, fastdata therefore sends `appName = "EXCEL"` with BQL requests by default. Whether that is covered by your Bloomberg agreement is for you to check; set `BQL_APP_NAME=` (empty) in `.env` to turn it off.

The server starts even if the Terminal is not logged in yet; it connects on the first request. `GET /health` shows the state of Bloomberg and GIE.

## API
| Endpoint | Returns |
|---|---|
| `POST /bloomberg/bdp` | One row per security: `security`, then one column per field |
| `POST /bloomberg/bdh` | One row per security and date: `security`, `date`, fields |
| `POST /bloomberg/bds` | One row per bulk row: `security`, `field`, bulk columns |
| `POST /bloomberg/bdib` | Intraday bars: `security`, `time` (UTC), `open`, `high`, `low`, `close`, `volume`, `numEvents`, `value` |
| `POST /bloomberg/bsrch` | The columns of the search result |
| `POST /bloomberg/bfld` | Fields: `id`, `mnemonic`, `description`, `datatype`, `ftype`, `category` |
| `POST /bloomberg/bql` | `{"names", "errors", "format", "frames"}`: one table per BQL item |
| `POST /gie/{gas_storage, gas_company, gas_country, lng_terminal, lng_lso, lng_country}` | One row per gas day |
| `GET /gie/{dataset}/targets` | Valid targets for a GIE dataset |
| `GET /health` | Bloomberg and GIE status |

- Responses are JSON (a list of records) by default; send `Accept: application/vnd.apache.arrow.stream` to get Arrow, which keeps the column types.
- Warnings (unknown security or field, no GIE data) are returned in the `X-Fastdata-Warnings` header.
- Errors are `{"error": ..., "detail": ...}` with status 400 (Bloomberg rejected the request), 422 (invalid input), 502 (GIE failed), 503 (Bloomberg or GIE not available) or 504 (Bloomberg timed out).

## Development
With [uv](https://docs.astral.sh/uv/) (`brew install uv` on a Mac):
```bash
uv sync                    # .venv with the server, the client (client/) and the dev tools
uv run pytest              # unit and end-to-end tests; no Bloomberg needed
uv run ruff check app tests client scripts
```
Without uv: `pip install -e . -e ./client` and `pip install --group dev` (pip 25.1+).

After changing dependencies in `pyproject.toml`, update the lockfile and the pip requirements:
```bash
uv lock
uv export --frozen --no-default-groups --no-emit-project --no-emit-workspace --emit-index-url -o requirements.txt
```
`blpapi` and polars' compatibility build are only installed on Windows. Live tests check a running server with a logged-in Terminal from wherever the client runs: set `FASTDATA_URL` (e.g. `FASTDATA_URL=http://win-tgqdbtcv0op:8000` in `.env`) and run `uv run pytest -m live`. With `RECORD_DIR` set on the server, its recordings can be copied to `recordings/`, where `tests/test_recordings.py` replays them; they contain Bloomberg data and are not committed. `scripts/check_bbg.py` checks the Bloomberg connection on its own.

## Planned Improvements
- Add background job handling
    - Integrate Redis, Celery, and Flower to manage and monitor long-running or large Bloomberg queries asynchronously
- Rate-limit sensitive endpoints to prevent abuse
- Create Docker support
- Add caching for repeated queries
