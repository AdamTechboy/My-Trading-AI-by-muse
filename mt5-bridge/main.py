"""Entry point for the read-only MT5 bridge service.

Run on the Windows PC that has the MT5 terminal, from this directory:

    python main.py

Binds to 127.0.0.1 only — the bridge is reachable from this machine
and nowhere else. Port from ``MT5_BRIDGE_PORT`` (default 8001).
"""

import os

import uvicorn

from mt5_bridge import app

if __name__ == "__main__":
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=int(os.environ.get("MT5_BRIDGE_PORT", "8001")),
    )
