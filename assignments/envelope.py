"""Checking a sealed result before it is stored.

A sealed file is one flat JSON object. Some fields are readable by design (the header) and
the rest is ciphertext. The server cannot check the ciphertext, but it can refuse a file
whose readable part carries anything it should not: a student's name above all.
"""
import json

# Readable fields an uploaded result may carry. Nothing here identifies a student.
HEADER = {'wyz', 'kit', 'lesson', 'title', 'finished', 'badge', 'kid', 'run'}
# Ciphertext: the wrapped key, the sealed result, and the student's own sealed copy.
SEALED = {'key', 'iv', 'data', 'keep', 'keepIv'}
REQUIRED = {'wyz', 'lesson', 'kid', 'run', 'key', 'iv', 'data'}


class BadEnvelope(ValueError):
    pass


def parse(raw):
    """Return the envelope as a dict (key order kept), or raise BadEnvelope."""
    try:
        env = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise BadEnvelope('This is not a Wyzcon result file.')
    if not isinstance(env, dict) or env.get('wyz') != 1:
        raise BadEnvelope('This is not a Wyzcon result file.')
    extra = set(env) - HEADER - SEALED
    if extra:
        # 'student' lands here on purpose: a name outside the seal is refused, not stored.
        raise BadEnvelope('A result sent to Wyzcon Worlds may not carry these readable fields: ' + ', '.join(sorted(extra)) + '.')
    missing = REQUIRED - set(env)
    if missing:
        raise BadEnvelope('The result file is missing: ' + ', '.join(sorted(missing)) + '.')
    for name in SEALED | {'kid', 'run', 'lesson'}:
        if name in env and (not isinstance(env[name], str) or not env[name]):
            raise BadEnvelope('The result file has a bad "%s".' % name)
    for name in ('title', 'badge', 'kit', 'finished'):
        if name in env and not isinstance(env[name], (str, int, float)):
            raise BadEnvelope('The result file has a bad "%s".' % name)
        if isinstance(env.get(name), str) and len(env[name]) > 200:
            raise BadEnvelope('The result file has a bad "%s".' % name)
    return env
