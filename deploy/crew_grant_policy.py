"""Persist and check scoped grants in the central coordination policy."""

import json

from crew_grant_command import GrantCommandError, grant_applies

GRANTS = 'ownerCapabilityGrants'


def write_policy_grant(db, grant, directory, *, apply_communication=None):
    """Apply inside the grant writer transaction to its checked policy revision."""
    if grant['revision'] != directory['revision']:
        raise GrantCommandError('Crew policy or directory changed.')
    row = db.execute('SELECT payload,revision FROM coordination_policy WHERE id=1').fetchone()
    if row is None or row[1] != directory['databaseRevision']:
        raise GrantCommandError('Crew policy changed.')
    policy = json.loads(row[0])
    if grant['capability'] == 'communicate':
        if apply_communication is None:
            raise GrantCommandError('Crew communication enforcement is unavailable.')
        apply_communication(policy, grant, directory)
    grants = policy.setdefault(GRANTS, {})
    grants[grant['requestId']] = grant
    policy['version'] += 1
    updated = db.execute(
        'UPDATE coordination_policy SET payload=?, revision=revision+1 WHERE id=1 AND revision=?',
        (json.dumps(policy, separators=(',', ':')), row[1]),
    ).rowcount
    if updated != 1:
        raise GrantCommandError('Crew policy changed.')
    return {'state': 'recorded', 'grant': grant, 'policyVersion': policy['version']}


def allows(policy, directory, *, member_id, session_id, capability, recipient_session_id=None):
    """Use authenticated actor metadata and current roster for each protected action."""
    return any(
        grant.get('revoked') is not True and grant_applies(
            grant, directory, member_id=member_id, session_id=session_id,
            capability=capability, recipient_session_id=recipient_session_id,
        )
        for grant in policy.get(GRANTS, {}).values()
    )
