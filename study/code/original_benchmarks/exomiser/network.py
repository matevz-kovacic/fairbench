"""Bound network recovery and identify the public Exomiser storage alias.

Archive identity stays with the requested URL and whole-file checksum. Changing
the transport endpoint never changes that identity or weakens TLS verification.
"""

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import http.client
import socket
import ssl
import time
import urllib.error
from urllib.parse import urlsplit


RECOVERY_SECONDS = 30 * 60
SOCKET_TIMEOUT = 30
TRANSIENT_STATUSES = {408, 425, 429, 500, 502, 503, 504}


def urls(url):
    address = urlsplit(url)
    candidates = [url]

    if (address.scheme == "https" and address.hostname == "data.monarchinitiative.org"
            and address.port in (None, 443) and not address.username and not address.password
            and not address.query and not address.fragment
            and address.path.startswith(("/exomiser/data/", "/exomiser/latest/"))):
        # Monarch documents this public bucket; it serves the same Exomiser objects.
        candidates.append("https://storage.googleapis.com/data-public-monarchinitiative" + address.path)

    return candidates


def retryable(error):
    if isinstance(error, urllib.error.HTTPError):
        return error.code in TRANSIENT_STATUSES

    if isinstance(error, urllib.error.URLError):
        error = error.reason

    if isinstance(error, (ssl.SSLCertVerificationError, ssl.CertificateError)):
        return False

    return isinstance(error, (socket.gaierror, TimeoutError, ConnectionError, ssl.SSLError,
                              http.client.IncompleteRead, http.client.RemoteDisconnected))


def reason(error):
    held = error.reason if isinstance(error, urllib.error.URLError) else error

    if isinstance(held, socket.gaierror):
        return "DNS unavailable"

    if isinstance(error, urllib.error.HTTPError):
        return "HTTP " + str(error.code)

    return "connection interrupted"


class Recovery:
    """Allow an outage to recover without treating permanent or local errors as network failures."""

    def __init__(self, *, seconds=None):
        self.seconds = RECOVERY_SECONDS if seconds is None else seconds
        self.started = None
        self.attempts = 0

    def progress(self):
        """Only newly received payload ends an outage, not headers or retry attempts."""
        self.started = None
        self.attempts = 0

    def delay(self, error):
        if not retryable(error):
            raise error

        now = time.monotonic()

        if self.started is None:
            self.started = now

        remaining = self.seconds - (now - self.started)

        if remaining <= 0:
            raise RuntimeError("Network recovery exhausted after " + str(self.seconds)
                               + " seconds without payload progress. Verified download chunks are retained for retry.") from error

        delay = max(min(60, 2 ** min(self.attempts, 6)), _retry_after(error))
        self.attempts += 1

        return min(delay, remaining)


def _retry_after(error):
    if not isinstance(error, urllib.error.HTTPError) or not error.headers:
        return 0

    value = error.headers.get("Retry-After", "")

    if value.isdigit():
        return int(value)

    try:
        deadline = parsedate_to_datetime(value)

        return max(0, (deadline - datetime.now(timezone.utc)).total_seconds())

    except (TypeError, ValueError, OverflowError):
        return 0
