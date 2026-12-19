from pathlib import Path
from urllib.parse import urlsplit

import uvicorn

from .api import create_app
from .config import Settings

if __name__ == "__main__":
    settings = Settings.from_root(Path.cwd())
    callback = settings.options.get("HARNESS_CHATGPT_OAUTH_REDIRECT_URI")
    port = urlsplit(callback).port if callback else 8765
    # A loopback callback contains an OAuth code and must stay out of access logs.
    uvicorn.run(create_app(settings), host=settings.options.get("HARNESS_BIND_HOST") or "127.0.0.1",
                port=port or 8765, proxy_headers=False, access_log=False,
                timeout_graceful_shutdown=5)
