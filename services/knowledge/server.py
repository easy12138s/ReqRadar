"""knowledge-service uvicorn 入口：python -m services.knowledge.server"""

from __future__ import annotations

import os

import uvicorn


def main() -> None:
    port = int(os.environ.get("KNOWLEDGE_SERVICE_PORT", "8006"))
    uvicorn.run(
        "services.knowledge.app:app",
        host="0.0.0.0",
        port=port,
        log_level=os.environ.get("LOG_LEVEL", "info").lower(),
    )


if __name__ == "__main__":
    main()
