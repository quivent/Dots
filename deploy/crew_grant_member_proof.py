"""Authenticate an exact Crew session for one delegated operation."""

import time
import uuid

from crew_grant_command import GrantCommandError
from crew_grant_proof import verify_signature

NAMESPACE = 'fmvision-crew-member-action-v1'


def verify_member_action(envelope, directory, allowed_signers, *, now=None):
    fields = {'sessionId', 'revision', 'operation', 'arguments', 'expiresAt', 'signature'}
    if not isinstance(envelope, dict) or envelope.keys() != fields:
        raise GrantCommandError('Invalid member action envelope.')
    session = envelope['sessionId']
    try:
        exact = isinstance(session, str) and str(uuid.UUID(session)) == session
    except ValueError:
        exact = False
    expires = envelope['expiresAt']
    signature = envelope['signature']
    now = time.time() if now is None else now
    operation = envelope['operation']
    if (
        not exact
        or operation not in ('enroll', 'self-policy', 'read-revision')
        or (operation == 'read-revision' and (envelope['revision'] is not None or envelope['arguments'] != {}))
        or (operation != 'read-revision' and envelope['revision'] != directory['revision'])
        or not isinstance(envelope['arguments'], dict)
        or type(expires) is not int or not now < expires <= now + 300
        or not isinstance(signature, str) or len(signature) > 4096 or not signature.isascii()
    ):
        raise GrantCommandError('Member action proof is invalid or stale.')
    matches = [row for row in directory['rosterBindings'] if row['sessionId'] == session]
    if len(matches) != 1:
        raise GrantCommandError('The bound Crew session is no longer current.')
    verify_signature(envelope, allowed_signers, principal='crew-session-' + session, namespace=NAMESPACE)
    return matches[0]['memberId'], session
