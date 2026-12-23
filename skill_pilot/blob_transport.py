"""Persistent HTTP connections for idempotent team blob GETs and PUTs."""
from contextlib import contextmanager
from http import client
from io import BytesIO
import threading
from urllib import error, parse, request

from .labels import NoRedirect

_local = threading.local()
_ERROR_BODY_LIMIT = 64 * 1024


def close():
    connection = getattr(_local, 'connection', None)
    if connection is not None:
        connection.close()
        del _local.connection


def _direct(req, timeout):
    address = parse.urlsplit(req.full_url)
    target = (address.scheme, address.hostname, address.port, timeout)
    if getattr(_local, 'target', None) != target:
        close()
    if not hasattr(_local, 'connection'):
        factory = client.HTTPSConnection if address.scheme == 'https' else client.HTTPConnection
        _local.connection = factory(address.hostname, address.port, timeout=timeout)
        _local.target = target
    connection = _local.connection
    connection.request(req.get_method(), req.selector, body=req.data, headers=dict(req.header_items()))
    return connection.getresponse()


@contextmanager
def open_response(req, timeout):
    proxies = request.getproxies()
    if proxies.get(req.type) and not request.proxy_bypass(req.host):
        # Keep urllib's proxy discovery, CONNECT, proxy credentials and platform settings.
        with request.build_opener(NoRedirect).open(req, timeout=timeout) as response:
            yield response
        return

    rewind = req.data if hasattr(req.data, 'seek') else None
    offset = rewind.tell() if rewind is not None else None
    for attempt in range(2):
        try:
            response = _direct(req, timeout)
            break
        except (OSError, client.HTTPException):
            close()
            if rewind is not None:
                rewind.seek(offset)
    else:
        with request.build_opener(NoRedirect).open(req, timeout=timeout) as response:
            yield response
        return

    try:
        if not 200 <= response.status < 300:
            body = BytesIO(response.read(_ERROR_BODY_LIMIT))
            raise error.HTTPError(req.full_url, response.status, response.reason, response.headers, body)
        yield response
    finally:
        # Abandoned response bodies must never be mistaken for the next response.
        complete = response.isclosed()
        response.close()
        if not complete:
            close()
