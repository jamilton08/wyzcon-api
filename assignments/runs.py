"""Run ids.

When a student opens an assignment link the server hands out a run id. It comes back in the
sealed result. The id is signed with the server's secret, so the server can tell a run id it
handed out from one somebody made up, and can read back when it was handed out, without
keeping a row for every page load.
"""
import secrets
from datetime import datetime, timezone

from django.conf import settings
from django.core import signing

SALT = 'wyzcon.run.v1'


class BadRun(ValueError):
    pass


def issue(assignment):
    return signing.dumps({'a': assignment.pk, 'r': secrets.token_hex(8)}, salt=SALT, compress=False)


def check(token, assignment):
    """Return (run, opened_at) for a run id this server issued for this assignment, or raise BadRun."""
    if not isinstance(token, str) or len(token) > 300:
        raise BadRun('The result has no run id.')
    try:
        data = signing.loads(token, salt=SALT, max_age=settings.RUN_MAX_AGE_DAYS * 86400)
    except signing.SignatureExpired:
        raise BadRun('This run started too long ago. Open the assignment link again and finish from there.')
    except signing.BadSignature:
        raise BadRun('The run id in this result was not issued by Wyzcon Worlds.')
    if not isinstance(data, dict) or data.get('a') != assignment.pk or not isinstance(data.get('r'), str):
        raise BadRun('The run id in this result belongs to a different assignment.')
    return data['r'], opened_at(token)


def opened_at(token):
    """When the run id was signed. Django's signer stores the time as base62 seconds."""
    stamp = token.rsplit(':', 2)[-2]
    return datetime.fromtimestamp(signing.b62_decode(stamp), tz=timezone.utc)
