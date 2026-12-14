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


# A team's result also names its team. The server already knows a team's name and code.
TEAM_HEADER = {'team', 'teamName'}


def parse(raw, team=False):
    """Return the envelope as a dict (key order kept), or raise BadEnvelope.

    team=True is a team's result: it may carry the team's code and name, and has no run id.
    """
    try:
        env = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise BadEnvelope('This is not a Wyzcon result file.')
    if not isinstance(env, dict) or env.get('wyz') != 1:
        raise BadEnvelope('This is not a Wyzcon result file.')
    extra = set(env) - HEADER - SEALED - (TEAM_HEADER if team else set())
    if extra:
        # 'student' lands here on purpose: a name outside the seal is refused, not stored.
        raise BadEnvelope('A result sent to Wyzcon Worlds may not carry these readable fields: ' + ', '.join(sorted(extra)) + '.')
    missing = (REQUIRED - {'run'} if team else REQUIRED) - set(env)
    if missing:
        raise BadEnvelope('The result file is missing: ' + ', '.join(sorted(missing)) + '.')
    for name in SEALED | {'kid', 'run', 'lesson'}:
        if name in env and (not isinstance(env[name], str) or not env[name]):
            raise BadEnvelope('The result file has a bad "%s".' % name)
    for name in ('title', 'badge', 'kit', 'finished', 'team', 'teamName'):
        if name in env and not isinstance(env[name], (str, int, float)):
            raise BadEnvelope('The result file has a bad "%s".' % name)
        if isinstance(env.get(name), str) and len(env[name]) > 200:
            raise BadEnvelope('The result file has a bad "%s".' % name)
    return env
