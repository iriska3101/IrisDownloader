"""Use fresh HTTP sockets for ordinary Bot API calls; no retry on timeout."""
import httpx
from telegram.request import HTTPXRequest
from utils.upload_trace import attach_upload_trace


def new_bot_request():
    # A bounded pool, but do not retain idle connections between requests.
    # Telegram API uploads have shown intermittent, multi-minute stalls.
    return HTTPXRequest(
        http_version="1.1",
        connection_pool_size=16,
        httpx_kwargs={
            "limits": httpx.Limits(max_connections=16, max_keepalive_connections=0),
            "event_hooks": {"request": [attach_upload_trace]},
        },
    )
