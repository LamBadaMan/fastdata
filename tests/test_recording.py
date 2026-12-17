from datetime import date, datetime, time

from app.bloomberg import recording


def test_round_trip_keeps_python_types(tmp_path):
    record = {
        "request": {"payload": {"startDate": "20240101"}},
        "messages": [
            {
                "type": "X",
                "data": {
                    "d": date(2024, 1, 2),
                    "t": datetime(2024, 1, 2, 9, 30),
                    "h": time(9, 30),
                    "v": [1.5, None, "a"],
                },
            }
        ],
    }
    path = recording.save(tmp_path, "HistoricalDataRequest", record)
    assert path.name.endswith("_HistoricalDataRequest.json")
    assert recording.load(path) == record
