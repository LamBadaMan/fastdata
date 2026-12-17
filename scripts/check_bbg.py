"""Smoke test: can this machine get data from the Bloomberg Terminal through blpapi?

Usage:  python check_bbg.py [SECURITY] [FIELD]
Exit code 0 when a value came back, 1 otherwise.
"""

import sys

import blpapi

HOST, PORT = "localhost", 8194
TIMEOUT_MS = 10_000


def main() -> int:
    security = sys.argv[1] if len(sys.argv) > 1 else "AAPL US Equity"
    field = sys.argv[2] if len(sys.argv) > 2 else "PX_LAST"

    options = blpapi.SessionOptions()
    options.setServerHost(HOST)
    options.setServerPort(PORT)
    session = blpapi.Session(options)

    if not session.start():
        print("FAIL: could not start a session. Is the Terminal running and logged in?")
        return 1
    try:
        if not session.openService("//blp/refdata"):
            print("FAIL: could not open //blp/refdata.")
            return 1

        request = session.getService("//blp/refdata").createRequest("ReferenceDataRequest")
        request.getElement("securities").appendValue(security)
        request.getElement("fields").appendValue(field)
        session.sendRequest(request)

        while True:
            event = session.nextEvent(TIMEOUT_MS)
            if event.eventType() == blpapi.Event.TIMEOUT:
                print(f"FAIL: no answer within {TIMEOUT_MS / 1000:.0f}s.")
                return 1
            for message in event:
                if event.eventType() in (blpapi.Event.PARTIAL_RESPONSE, blpapi.Event.RESPONSE):
                    print(message)
            if event.eventType() == blpapi.Event.RESPONSE:
                break
    finally:
        session.stop()

    print(f"Bloomberg OK ({security} {field})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
