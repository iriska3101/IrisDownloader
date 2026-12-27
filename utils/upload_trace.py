"""Redacted HTTPX timings for one sendVideo request; no request data logged."""
from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

_active = ContextVar("video_upload_trace", default=None)
_EVENTS = {
    "connection.connect_tcp.started": "tcp_start",
    "connection.connect_tcp.complete": "tcp_complete",
    "connection.start_tls.started": "tls_start",
    "connection.start_tls.complete": "tls_complete",
    "http11.send_request_headers.started": "headers_start",
    "http11.send_request_headers.complete": "headers_complete",
    "http11.send_request_body.started": "body_start",
    "http11.send_request_body.complete": "body_complete",
    "http11.receive_response_headers.started": "response_start",
    "http11.receive_response_headers.complete": "response_headers",
    "http11.receive_response_body.complete": "response_body_complete",
}


def mark(job_id, started, stage):
    elapsed = monotonic() - started
    print(f"UPLOAD TRACE {job_id}: {stage} elapsed={elapsed:.3f}s", flush=True)


@contextmanager
def trace_upload(job_id):
    started = monotonic()
    token = _active.set((job_id, started))
    mark(job_id, started, "upload_start")
    try:
        yield
    finally:
        mark(job_id, started, "upload_end")
        _active.reset(token)


async def attach_upload_trace(request):
    ctx = _active.get()
    if ctx is None or request.url.path.rsplit("/", 1)[-1] != "sendVideo":
        return
    job_id, started = ctx
    async def trace(name, _info):
        # Never log the trace payload: headers, URL and credentials may appear.
        label = _EVENTS.get(name)
        if label is not None:
            mark(job_id, started, label)
        elif name.endswith(".failed"):
            label = _EVENTS.get(name[:-len(".failed")] + ".started")
            if label is not None:
                mark(job_id, started, label + "_failed")
    request.extensions["trace"] = trace
