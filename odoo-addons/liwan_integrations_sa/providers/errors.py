# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The one provider error every provider function raises, and how a failed request is classified."""
import requests
from urllib3.exceptions import NewConnectionError


class ProviderError(Exception):
    """The provider refused or could not be reached; `retryable` says whether a later attempt may succeed.

    `retryable` is set only when the request certainly did not reach the provider (connection refused, DNS) or the
    provider asked to slow down (429). `unconfirmed` is set when it may have reached the provider (a timeout after the
    request was written, a 5xx): an action that costs money is then never repeated automatically.
    """

    def __init__(self, message, retryable, code=None, unconfirmed=False):
        super().__init__(message)
        self.retryable = retryable
        self.unconfirmed = unconfirmed
        # The provider's own error code (Meta's numeric code, TikTok's `code`), when the answer carried one.
        self.code = code


def never_sent(error):
    """Whether the request certainly did not reach the provider: the connection was refused, timed out or the name failed.

    ``requests`` raises ``ConnectionError(err, request=request)`` from ``HTTPAdapter.send`` for a ``MaxRetryError``,
    so urllib3's ``NewConnectionError`` (its name-resolution error is a subclass) reaches the caller wrapped in
    ``args[0]`` of that ``ConnectionError``, not in ``reason``. It is raised before any byte is written.
    """
    if isinstance(error, requests.ConnectTimeout):
        return True
    if isinstance(error, NewConnectionError):
        return True
    inner = [getattr(error, 'reason', None), *error.args, error.__cause__, error.__context__]
    return any(isinstance(item, BaseException) and never_sent(item) for item in inner)
