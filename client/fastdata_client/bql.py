"""BqlResult: one DataFrame per BQL item.

Same behaviour as the server's app/bloomberg/bql.py BqlResult (and polars-bloomberg's); the
server's tests check that both combine() the same way.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

import polars as pl


@dataclass
class BqlResult:
    """One DataFrame per BQL item, with the item names and any error messages."""

    dataframes: list[pl.DataFrame] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def __getitem__(self, index: int) -> pl.DataFrame:
        return self.dataframes[index]

    def __len__(self) -> int:
        return len(self.dataframes)

    def __iter__(self) -> Iterator[pl.DataFrame]:
        return iter(self.dataframes)

    def combine(
        self,
        on: str | Sequence[str] | None = None,
        *,
        how: str = "full",
        allow_common_columns: bool = True,
    ) -> pl.DataFrame:
        """Join all items into one DataFrame.

        on=None joins each frame on all columns it shares with the result so far.
        With `on`, frames are joined on those columns with `how`; other columns that appear in
        more than one frame get the item name as suffix (DATE_#ret), unless
        allow_common_columns=False, which raises instead.
        """
        if not self.dataframes:
            if self.errors:
                raise ValueError("BQL query failed: " + "; ".join(self.errors))
            return pl.DataFrame()

        frames = list(self.dataframes)
        if on is None:
            result = frames[0]
            for name, frame in zip(self.names[1:], frames[1:], strict=True):
                common = [c for c in result.columns if c in frame.columns]
                if not common:
                    raise ValueError(f"Item {name!r} shares no column with the others; pass on=.")
                result = result.join(frame, on=common, how="full", coalesce=True)
            return result

        keys = [on] if isinstance(on, str) else list(on)
        for name, frame in zip(self.names, frames, strict=True):
            missing = [k for k in keys if k not in frame.columns]
            if missing:
                raise ValueError(f"Item {name!r} has no column(s) {missing}.")

        counts: dict[str, int] = {}
        for frame in frames:
            for column in frame.columns:
                if column not in keys:
                    counts[column] = counts.get(column, 0) + 1
        shared = {c for c, n in counts.items() if n > 1}
        if shared and not allow_common_columns:
            raise ValueError(f"Columns {sorted(shared)} appear in several items.")

        renamed = [
            frame.rename({c: f"{c}_{name}" for c in frame.columns if c in shared})
            for name, frame in zip(self.names, frames, strict=True)
        ]
        result = renamed[0]
        for frame in renamed[1:]:
            result = result.join(frame, on=keys, how=how, coalesce=True)
        return result
