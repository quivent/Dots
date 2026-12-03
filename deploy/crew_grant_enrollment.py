"""Canonical roster write for explicitly delegated enrollment."""

import json
import re
import uuid

from crew_grant_command import GrantCommandError
from crew_grant_policy import allows


def enroll_existing(db, *, read_directory, actor, verified_target, member_id, name):
    """Enroll a target attested by the trusted native connector.

    The caller authenticates actor and verifies verified_target independently
    of the request body. This operation cannot create a session or set grants.
    """
    if not isinstance(member_id, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', member_id):
        raise GrantCommandError('A stable Crew member ID is required.')
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80 or not name.isprintable():
        raise GrantCommandError('A printable Crew display name is required.')
    fields = ('sessionId', 'serverId', 'accountId', 'codexHome')
    if not all(isinstance(verified_target.get(key), str) and verified_target[key] for key in fields):
        raise GrantCommandError('An exact native session and publisher binding are required.')
    session = verified_target['sessionId']
    try:
        if str(uuid.UUID(session)) != session:
            raise ValueError()
    except ValueError:
        raise GrantCommandError('The attested session ID must be a canonical UUID.') from None

    actor_id, actor_session = actor
    db.execute('BEGIN IMMEDIATE')
    try:
        directory = read_directory(db)
        policy_row = db.execute('SELECT payload FROM coordination_policy WHERE id=1').fetchone()
        roster_row = db.execute("SELECT payload FROM records WHERE key='roster'").fetchone()
        if policy_row is None or roster_row is None:
            raise GrantCommandError('The central Crew policy or roster is unavailable.')
        if not allows(json.loads(policy_row[0]), directory, member_id=actor_id,
                      session_id=actor_session, capability='enroll'):
            raise GrantCommandError('The authenticated session has no enrollment grant.')
        roster = json.loads(roster_row[0])
        member = {key: verified_target[key] for key in fields}
        member.update(id=member_id, name=name.strip(), role='Crew Member', lifecycle='active')
        for existing in roster['crew']:
            if existing['id'] == member_id or existing.get('sessionId') == session:
                if all(existing.get(key) == value for key, value in member.items()):
                    db.commit()
                    return {'state': 'already-enrolled', 'member': member}
                raise GrantCommandError('The member ID or native session is already registered.')
        roster['crew'].append(member)
        db.execute("UPDATE records SET payload=? WHERE key='roster'", (json.dumps(roster),))
        db.commit()
        return {'state': 'enrolled', 'member': member}
    except BaseException:
        db.rollback()
        raise
