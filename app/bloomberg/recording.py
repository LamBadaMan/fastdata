"""Record mode: save each request and Bloomberg's raw answer as JSON.

Recordings made in the VM become the test fixtures on the Mac. Dates, datetimes and times are
tagged so they come back as the same Python types.
"""

import json
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

_TAGS = {
    "__datetime__": datetime.fromisoformat,
    "__date__": date.fromisoformat,
    "__time__": time.fromisoformat,
}


def _default(value: Any) -> Any:
    if isinstance(value, datetime):  # before date: datetime is a date subclass
        return {"__datetime__": value.isoformat()}
    if isinstance(value, date):
        return {"__date__": value.isoformat()}
    if isinstance(value, time):
        return {"__time__": value.isoformat()}
    return str(value)  # anything unexpected is kept readable rather than failing the request


def _object_hook(obj: dict) -> Any:
    if len(obj) == 1:
        ((key, value),) = obj.items()
        if key in _TAGS:
            return _TAGS[key](value)
    return obj


def dumps(record: Any) -> str:
    return json.dumps(record, default=_default, indent=1, ensure_ascii=False)


def loads(text: str) -> Any:
    return json.loads(text, object_hook=_object_hook)


def save(directory: Path, name: str, record: dict) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{datetime.now():%Y%m%d-%H%M%S-%f}_{name}.json"
    path.write_text(dumps(record), encoding="utf-8")
    return path


def load(path: Path) -> dict:
    return loads(Path(path).read_text(encoding="utf-8"))
