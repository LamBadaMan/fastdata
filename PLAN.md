# fastdata v2 – Plan

Rewrite fastdata (server and client) so it offers the same functions as
[polars-bloomberg](https://pypi.org/project/polars-bloomberg/) (`bdp`, `bdh`, `bdib`, `bsrch`, `bql`),
plus `bds` and `bfld`. Everything returns polars DataFrames. The server runs in the Windows VM next
to the Bloomberg Terminal. The client runs on the Mac and reaches the server over Tailscale, as today.

## Decisions

| Topic | Decision |
|---|---|
| Bloomberg backend | Our own layer on `blpapi`, following polars-bloomberg's design (Apache-2.0). Replaces `blp`. |
| Data library | polars everywhere. pandas only remains inside gie-py. |
| Server → client transfer | Arrow IPC for the client, JSON for Swagger/curl (chosen by the `Accept` header) |
| Bloomberg session | One long-lived session, started when the app starts. Each request gets its own event queue. Reconnects automatically. |
| VM and network | **Unchanged.** The existing Tailscale setup stays as it is, with no changes to the VM's network, firewall, Tailscale or SSH settings. |
| Client location | `client/` in this repo, as a uv workspace member |
| Installing | uv with a lockfile (`uv.lock`) on the Mac and in the VM; a pinned `requirements.txt` exported from it for people without uv |
| Running in the VM | Only on demand: double-click `fastdata.cmd`; stop with Ctrl+C or by closing its window. No service, no autostart. |
| Extras | None for now (`bdit`, caching and background jobs can come later) |

## Setup (as it is today)

```
Mac                                               Windows VM "win-tgqdbtcv0op"
  fastdata_client ──── Tailscale ────────────────►  uvicorn :8000
  FASTDATA_URL=http://win-tgqdbtcv0op:8000           └─ blpapi ──► Terminal (localhost:8194)
                                                     └─ gie-py ──► GIE API (GIE_KEY in .env)
```

- **Server address binding:** the server listens on `0.0.0.0:8000`, as before.
- **Client configuration:** the client reads `FASTDATA_URL` from `.env`. No machine name is hard-coded.
- **Installing in the VM:** once, `scripts\install.ps1`. It installs uv, x64 Python 3.12 and the locked packages into `.venv`, creates `.env`, checks Bloomberg and adds a desktop shortcut. It needs no admin rights and leaves other Python installations alone.
- **Updating the server:** get the new code the way you have so far, e.g. with `git pull`, then start `fastdata.cmd` again. Each start brings `.venv` in line with `uv.lock`.
- **Windows only:** `blpapi` and polars' compatibility build are installed only on Windows. The compatibility build covers the x64 emulation on the ARM VM.
- **Live checks:** run in the VM by you. Record mode saves Bloomberg's raw responses there, and you send them to the Mac, e.g. with Taildrop. They become test fixtures.

## API

All Bloomberg endpoints are POST under `/bloomberg`.

| Endpoint | Like polars-bloomberg | Output |
|---|---|---|
| `/bdp` | `bdp(securities, fields, overrides, options)` | Wide: `security` plus one column per field |
| `/bdh` | `bdh(securities, fields, start_date, end_date, overrides, options)` | Wide: `security`, `date`, then the fields |
| `/bdib` | `bdib(security, event_type, interval, start_datetime, end_datetime, options)` | `security, time (UTC), open, high, low, close, volume, numEvents, value` |
| `/bsrch` | `bsrch(domain, overrides, options)` | The columns of the search result |
| `/bql` | `bql(expression)` → `BqlResult` | One frame per item, plus `names` and `errors` |
| `/bds` | new | Long: `security`, `field`, then the bulk columns |
| `/bfld` | new (field search on `//blp/apiflds`) | `id, mnemonic, description, datatype, …` |

- **GIE:** `POST /gie/gas_storage`, `/gie/gas_company`, `/gie/gas_country`, `/gie/lng_terminal`, `/gie/lng_lso`, `/gie/lng_country`. Same request body as before: `target`, `start_date`, `end_date`.
  - One row per gas day, oldest first. `gasDayStart` is a date and `updatedAt` a datetime. Numbers are floats, and `-` (no value) becomes null instead of 0.
  - `GET /gie/<dataset>/targets` lists the valid targets, with code and country/company/full name.
  - Without `GIE_KEY` the server still starts; the GIE endpoints answer 503. GIE failures answer 502.
- **Health:** `GET /health` reports the status of the Bloomberg session and GIE.
- **Input conventions:**
  - `securities` and `fields` can be a string or a list.
  - `overrides` can be a dict or a list of (name, value) pairs.
  - Dates can be given as `date`, `YYYYMMDD` or `YYYY-MM-DD`.
  - A bad security or field gives nulls with a warning, not an error.
- **Response formats:**
  - Default: JSON, a list of records with dates as ISO strings.
  - With `Accept: application/vnd.apache.arrow.stream`: an Arrow IPC stream, which keeps the column types.
  - `/bql` always answers with JSON `{"names", "errors", "format", "frames"}`. Each frame is a list of records, or base64 Arrow when Arrow was asked for.
  - Warnings travel in the `X-Fastdata-Warnings` header as a JSON list.
- **Errors** (body: `{"error": <exception name>, "detail": <message>}`):
  - `BloombergError` (Bloomberg rejected the request) → 400
  - invalid input → 422
  - session not started or lost → 503
  - Bloomberg timed out → 504
  - GIE platform failed → 502; GIE not set up (no `GIE_KEY`) → 503

Client:

```python
from fastdata_client import FastData          # reads FASTDATA_URL from .env
with FastData() as fd:
    df  = fd.bdh("AAPL US Equity", "PX_LAST", start_date="20240101", end_date="20241231",
                 options={"periodicitySelection": "MONTHLY"})
    res = fd.bql("get(px_last) for(['IBM US Equity'])").combine(on="ID")
    fd.health()
```

- Returns `pl.DataFrame`, or `BqlResult` with `combine()`, indexing, `len` and iteration.
- Raises the same error types as the server.
- If the server can't be reached, the error names the URL.

## Layout

```
app/
  main.py                 # done: opens the Bloomberg session at startup, closes it at shutdown; adds the routers
  settings.py             # done: BLP_HOST, BLP_PORT, BLP_TIMEOUT_MS, GIE_KEY, RECORD_DIR
  bloomberg/              # no FastAPI code; only session.py imports blpapi
    session.py            # done: one session, an event queue per request, reconnect, record mode
    params.py             # done: checks and converts input (overrides, dates)
    parsers.py            # done: bdp, bdh, bds, bdib, bsrch, bfld
    query.py              # done: BQuery with all seven functions
    recording.py          # done: saves and loads recordings
    bql.py                # done: BQL parsing, BqlResult with combine()
    errors.py             # done
  gie/service.py          # done: gie-py's raw client, cleaned in polars
  api/                    # done: models, responses (Arrow/JSON), errors, warnings, routers/{bloomberg,gie,health}
scripts/check_bbg.py      # smoke test: one bdp call through blpapi
scripts/install.ps1       # one-time setup in the VM
fastdata.cmd              # start the server in a window (VM)
.env.example              # settings template; copied to .env by install.ps1
tests/                    # run on the Mac without blpapi; live tests are marked `live`
pyproject.toml, uv.lock    # uv project and workspace (with client/); .python-version = 3.12
requirements.txt          # pinned, exported from uv.lock, for pip users
client/fastdata_client/   # done: client.py (FastData), bql.py (BqlResult), errors.py
```

## Phases

1. **Clean-up.** *Done, apart from committing `client/`.*
   - Renamed the misnamed `__init__,py` files.
   - `pyproject.toml` (with ruff and pytest) replaces `requirements.txt`.
2. **Bloomberg core:** session, input checks, record mode, `bdp` and `bdh`. *Done; checked with tests, not yet against real Bloomberg.*
3. **Remaining functions:** `bdib`, `bds`, `bsrch`, `bfld`, then `bql` with `BqlResult.combine()`. *Done; checked with tests, not yet against real Bloomberg.*
4. **API layer.** *Done; tested with a fake Bloomberg, and the server starts on the Mac.*
   - Request models.
   - Ordinary (non-async) endpoints, so slow calls stop blocking other requests.
   - Arrow/JSON responses, the error mapping and `/health`.
   - Warnings (bad securities or fields) are sent to the caller in an `X-Fastdata-Warnings` header.
   - The old `blp`-based routers are removed. The old GIE routes stay as they are until phase 5.
5. **GIE** moved to polars and the same response path. *Done; tested with gie-py's client and its network call replaced. No real GIE call yet (no key on the Mac).*
6. **Client:** `FastData`, `FASTDATA_URL`, `health()`, clear errors; README. *Done; tested end to end against the server app and over real HTTP on the Mac.*
   - Same functions as the server, plus `gie()`, one method per GIE dataset and `gie_targets()`.
   - Server warnings become `FastDataWarning`; server errors become exceptions with the same names.
7. **First live run in the VM.** *Done on 2026-12-17: every function returned correct, typed data from the Terminal and GIE, from the Mac over Tailscale.*
   - Fixes from the run: polars under x64 emulation (`POLARS_SKIP_CPU_CHECK`), GIE `gasDayEnd` as a date, one BQL warning instead of two, a warning for securities with no data at all, and `BQL_APP_NAME=EXCEL` (as polars-bloomberg) so Bloomberg accepts BQL.
   - Live tests (`tests/test_live.py`, `uv run pytest -m live`) run from the Mac against the server in the VM.
   - The recordings stay local (Bloomberg data, ignored by git). `tests/test_recordings.py` replays them where they exist. The committed tests keep hand-written data, which matches the recorded structure.
   - Get the code into the VM and run `scripts\install.ps1`.
   - Start `fastdata.cmd` with `RECORD_DIR` set in `.env`.
   - Run the live tests and record real responses.
   - Replace the hand-written test fixtures with the recordings.

## Testing approach

- **Unit tests on the Mac:** only `session.py` imports `blpapi`. It is tested against a fake `blpapi`, and everything else against canned responses.
- **Live tests:** `pytest -m live`, run in the VM with the Terminal logged in.

## Risks

- **The VM's Python environment:** the new version needs polars 1.7 or newer, which the existing environment in the VM may not have yet. Under x64 emulation, polars may need its compatibility build.
- **Mac sleep pauses the VM** and can drop the Bloomberg session. The server reconnects on the next request, and `/health` reports it.
- **BQL responses are less documented** than the other services. We follow polars-bloomberg's parsing approach.
- **Breaking change:** the client API and the routes change (for example `/bdp` becomes `/bloomberg/bdp`). There is no compatibility layer.
