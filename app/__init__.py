"""fastdata server."""

import os
import platform
import sys

# Windows on ARM runs the server's x64 Python under emulation, where Python reports the machine
# as ARM64. polars then cannot read the CPU's features and refuses to load ("unknown feature
# flag"). The build polars uses on Windows (its compatibility build) only needs basic x64
# features (SSE3 to SSE4.2, POPCNT, CMPXCHG16B), which the emulation provides, so skip the check.
# This runs before anything in the app imports polars.
if sys.platform == "win32" and platform.machine().lower() == "arm64":
    os.environ.setdefault("POLARS_SKIP_CPU_CHECK", "1")
