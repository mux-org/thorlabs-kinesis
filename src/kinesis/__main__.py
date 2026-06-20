"""Console entry point: ``kinesis-api``.

Serves the FastAPI app with uvicorn.  Host/port come from the environment so the
container and a bare-metal run behave identically.
"""

from __future__ import annotations

import os


def main() -> None:
    import uvicorn

    uvicorn.run(
        "kinesis.app:app",
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
        log_level=os.environ.get("LOG_LEVEL", "info").lower(),
    )


if __name__ == "__main__":
    main()
