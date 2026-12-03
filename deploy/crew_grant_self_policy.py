"""Apply a delegated self-policy edit to the native communication policy."""

import json

from crew_grant_command import GrantCommandError
from crew_grant_policy import allows


def narrow_recipients(db, *, read_directory, actor, recipient_sessions):
    """Narrow the authenticated actor's managed native communication grant.

    The transport supplies actor from verified member credentials, never from
    request fields. The caller receives the resulting policy revision.
    """
    if (
        not isinstance(recipient_sessions, list)
        or len(recipient_sessions) > 32
        or not all(isinstance(session, str) for session in recipient_sessions)
        or len(set(recipient_sessions)) != len(recipient_sessions)
    ):
        raise GrantCommandError('Supply a list of distinct recipient session IDs.')
    member_id, session_id = actor
    db.execute('BEGIN IMMEDIATE')
    try:
        directory = read_directory(db)
        row = db.execute('SELECT payload,revision FROM coordination_policy WHERE id=1').fetchone()
        if row is None or row[1] != directory['databaseRevision']:
            raise GrantCommandError('Crew policy changed.')
        policy = json.loads(row[0])
        if not allows(policy, directory, member_id=member_id, session_id=session_id,
                      capability='self-policy'):
            raise GrantCommandError('The authenticated session has no self-policy grant.')
        grant = policy.get('operationsCoordinatorGrants', {}).get(member_id)
        if member_id in policy.get('initiatorIds', []) or not grant or grant['sessionId'] != session_id:
            raise GrantCommandError('There is no matching managed communication policy to edit.')
        current = grant['recipients']
        if not set(recipient_sessions).issubset(current):
            raise GrantCommandError('Only existing recipients can be retained.')
        grant['recipients'] = {session: current[session] for session in recipient_sessions}
        policy['version'] += 1
        db.execute('UPDATE coordination_policy SET payload=?,revision=revision+1 WHERE id=1',
                   (json.dumps(policy, separators=(',', ':')),))
        db.commit()
        return {'memberId': member_id, 'sessionId': session_id, 'policyVersion': policy['version'],
                'recipientSessions': recipient_sessions}
    except BaseException:
        db.rollback()
        raise
