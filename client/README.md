# fastdata-client

## Overview
A Python client for a `fastdata` server. It returns Bloomberg and GIE data as polars DataFrames,
with the same functions and arguments as [polars-bloomberg](https://pypi.org/project/polars-bloomberg/):
`bdp`, `bdh`, `bdib`, `bsrch`, `bql`, plus `bds` (bulk data) and `bfld` (field search).

Data travels as Arrow, so column types (dates, datetimes, integers, nulls) arrive as the server
built them. The client does not need Bloomberg software; only the server does.

## ⚠️ Disclaimer
This project is intended for educational purposes only. It is designed to run locally on a machine with a valid Bloomberg Terminal installation. This tool does not redistribute any Bloomberg data and does not bypass any licensing restrictions. Use of this software is still subject to Bloomberg’s licensing terms. The author assumes no responsibility for misuse.

## Installation
```bash
pip install -e path/to/fastdata/client
```
Requires Python 3.10 or newer.

Tell the client where the server is, in a `.env` file in your project or as an environment variable:
```
FASTDATA_URL=http://win-tgqdbtcv0op:8000
```
You can also pass it directly: `FastData("http://win-tgqdbtcv0op:8000")`.

## Usage
```python
from datetime import date
from fastdata_client import FastData

with FastData() as fd:
    # current values: one row per security
    fd.bdp(["AAPL US Equity", "MSFT US Equity"], ["PX_LAST", "NAME"])
    fd.bdp("IBM US Equity", "CRNCY_ADJ_PX_LAST", overrides={"EQY_FUND_CRNCY": "EUR"})

    # time series: one row per security and date
    fd.bdh(
        "AAPL US Equity",
        "PX_LAST",
        start_date=date(2024, 1, 1),
        end_date="2024-12-31",
        options={"periodicitySelection": "MONTHLY"},
    )

    # bulk data: one row per bulk row
    fd.bds("IBM US Equity", "DVD_HIST_ALL")

    # intraday bars (times in UTC)
    fd.bdib("AAPL US Equity", "TRADE", 60, "2024-01-02T14:30", "2024-01-02T21:00")

    # Bloomberg search and field search
    fd.bsrch("FI:SRCHEX.@COCO", {"LIMIT": 20})
    fd.bfld("last price")
    fd.bfld(fields=["PX_LAST"], documentation=True)

    # BQL: one DataFrame per item; combine() joins them
    result = fd.bql("get(px_last, name) for(['IBM US Equity', 'MSFT US Equity'])")
    result.combine()

    # GIE gas storage and LNG
    fd.gas_country("DE", "2024-01-01", "2024-03-31")
    fd.lng_terminal("zeebrugge", "2024-01-01", "2024-03-31")
    fd.gie_targets("gas_storage")  # valid targets for a dataset

    fd.health()  # is the server connected to Bloomberg and GIE?
```

### Warnings and errors
- Problems that still return data (an unknown security or field, no GIE data for the period)
  are shown as `FastDataWarning`. Turn them off with `FastData(warn=False)`.
- Errors are raised as exceptions that all derive from `FastDataError`:

| Exception | When |
|---|---|
| `BloombergError` | Bloomberg rejected the request |
| `InvalidInput` | Bad arguments: dates, names, ranges, ... |
| `BloombergConnectionError` | The server has no Bloomberg session (Terminal not running or logged in) |
| `BloombergTimeoutError` | Bloomberg went silent while answering |
| `GieError` / `GieUnavailable` | The GIE platform failed / GIE is not set up on the server |
| `ServerUnreachable` | The server can't be reached (VM off, Tailscale down, server not started) |
| `ServerTimeout` | No answer within the client's timeout; pass `FastData(timeout=...)` for big requests |
| `ServerError` | Anything else |

They also derive from the matching built-in exception, so `except ValueError` or
`except ConnectionError` work too.
