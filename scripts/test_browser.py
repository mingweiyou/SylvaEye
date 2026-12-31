"""Run the browser suite against a disposable local SQLite database."""

import os
import socket
import subprocess
import sys
import tempfile
import time
import threading
import uvicorn
from pathlib import Path

import httpx


def main():
    with tempfile.TemporaryDirectory() as tmp:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        api = f"http://127.0.0.1:{port}"
        env = dict(
            os.environ, DATABASE_URL="sqlite:///" + str(Path(tmp) / "test.db"), API_PROXY_TARGET=api, API_BASE_URL=api
        )
        os.environ["DATABASE_URL"] = env["DATABASE_URL"]
        backend = uvicorn.Server(uvicorn.Config("app.main:app", host="127.0.0.1", port=port, access_log=False))
        thread = threading.Thread(target=backend.run, daemon=True)
        thread.start()
        try:
            with httpx.Client(trust_env=False) as client:
                for _ in range(80):
                    if not thread.is_alive():
                        raise RuntimeError("Backend startup failed")
                    try:
                        if client.get(api + "/api/v1/health").is_success:
                            break
                    except httpx.HTTPError:
                        time.sleep(0.2)
                else:
                    raise TimeoutError
            npm = "npm.cmd" if os.name == "nt" else "npm"
            return subprocess.call([npm, "run", "e2e", "--", "--workers=1"], cwd="frontend", env=env)
        finally:
            backend.should_exit = True
            thread.join(timeout=10)
            # sqlite3.Connection context managers commit, but cycles can keep the Windows file open.
            import gc

            gc.collect()


if __name__ == "__main__":
    sys.exit(main())
