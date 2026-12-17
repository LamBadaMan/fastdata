"""Request bodies for the Bloomberg endpoints.

The models only check the JSON shape; BQuery checks the content (dates, ranges, names).
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

StrOrList = str | list[str]
OverridesIn = dict[str, Any] | list[tuple[str, Any]] | None

_SECURITIES = Field(examples=[["AAPL US Equity", "MSFT US Equity"]])
_OVERRIDES = Field(
    default=None,
    description="Mapping or list of [name, value] pairs.",
    examples=[{"EQY_FUND_CRNCY": "EUR"}],
)
_OPTIONS = Field(
    default=None,
    description="Extra request elements passed to Bloomberg as they are.",
    examples=[None],
)


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BdpRequest(_Body):
    securities: StrOrList = _SECURITIES
    fields: StrOrList = Field(examples=[["PX_LAST", "NAME"]])
    overrides: OverridesIn = _OVERRIDES
    options: dict[str, Any] | None = _OPTIONS


class BdhRequest(_Body):
    securities: StrOrList = _SECURITIES
    fields: StrOrList = Field(examples=[["PX_LAST"]])
    start_date: str = Field(description="YYYYMMDD or YYYY-MM-DD", examples=["2024-01-01"])
    end_date: str = Field(description="YYYYMMDD or YYYY-MM-DD", examples=["2024-01-31"])
    overrides: OverridesIn = _OVERRIDES
    options: dict[str, Any] | None = Field(
        default=None,
        description="Extra request elements passed to Bloomberg as they are.",
        examples=[{"periodicitySelection": "DAILY"}],
    )


class BdsRequest(_Body):
    securities: StrOrList = Field(examples=[["IBM US Equity"]])
    fields: StrOrList = Field(examples=[["DVD_HIST_ALL"]])
    overrides: OverridesIn = _OVERRIDES
    options: dict[str, Any] | None = _OPTIONS


class BdibRequest(_Body):
    security: str = Field(examples=["AAPL US Equity"])
    event_type: str = Field(
        default="TRADE",
        description="TRADE, BID, ASK, BID_BEST, ASK_BEST, BEST_BID or BEST_ASK",
    )
    interval: int = Field(default=1, description="Bar length in minutes, 1 to 1440")
    start_datetime: str = Field(
        description="ISO 8601; without a timezone it is taken as UTC",
        examples=["2024-01-02T14:30:00"],
    )
    end_datetime: str = Field(description="ISO 8601", examples=["2024-01-02T21:00:00"])
    options: dict[str, Any] | None = _OPTIONS


class BsrchRequest(_Body):
    domain: str = Field(examples=["FI:SRCHEX.@COCO"])
    overrides: OverridesIn = Field(
        default=None,
        description="Search parameters, e.g. LIMIT.",
        examples=[{"LIMIT": 20}],
    )
    options: dict[str, Any] | None = _OPTIONS


class BfldRequest(_Body):
    search: str | None = Field(default=None, examples=["last price"])
    fields: StrOrList | None = Field(default=None, examples=[None])
    documentation: bool = False
    options: dict[str, Any] | None = _OPTIONS


class BqlRequest(_Body):
    expression: str = Field(examples=["get(px_last) for(['IBM US Equity', 'MSFT US Equity'])"])


class GieRequest(_Body):
    target: str = Field(
        description="See GET /gie/<dataset>/targets for the valid names.", examples=["DE"]
    )
    start_date: str = Field(description="YYYY-MM-DD or YYYYMMDD", examples=["2024-01-01"])
    end_date: str = Field(description="YYYY-MM-DD or YYYYMMDD", examples=["2024-01-31"])
