"""Translate an explicit owner command to the existing Crew Operations API."""

import re


class GrantCommandError(ValueError):
    """The command cannot be applied to the current Crew directory."""


_PREFIX = re.compile(r'\AI grant(?=\s|$)', re.IGNORECASE)
_COMMUNICATION = re.compile(
    r'I grant ([\w-]+) permission to communicate with ([\w-]+)',
    re.IGNORECASE | re.ASCII,
)


def operations_request(message, directory, *, authenticated_owner):
    """Return an Operations request, or None for ordinary conversation text.

    The caller supplies authentication from transport metadata and submits the
    returned request via the existing revision-checked Operations writer.
    """
    if not _PREFIX.match(message):
        return None
    if authenticated_owner is not True:
        raise GrantCommandError('Only the authenticated owner can issue Crew grants.')
    match = _COMMUNICATION.fullmatch(message.strip())
    if not match:
        raise GrantCommandError(
            'Supported command: I grant <member ID> permission to communicate with <member ID>.'
        )

    def resolve(member_id):
        matches = [
            row for row in directory['rosterBindings']
            if row['memberId'].casefold() == member_id.casefold()
        ]
        if len(matches) != 1:
            raise GrantCommandError(f'No unique active Crew member matches {member_id}.')
        return matches[0]

    member, recipient = map(resolve, match.groups())
    if member['sessionId'] == recipient['sessionId']:
        raise GrantCommandError('Choose another Crew member as the recipient.')
    return {
        'action': 'appointCoordinator',
        'memberId': member['memberId'],
        'sessionId': member['sessionId'],
        'expectedRevision': directory['revision'],
        'scope': f'Owner authorized communication with {recipient["memberId"]}',
        'recipientSessions': [recipient['sessionId']],
    }


# The transport must verify a grant-specific owner proof covering the exact
# command, directory revision and request ID before calling this function.
_ENROLL = re.compile(
    r'I grant ([\w-]+) permission to enroll Crew members', re.IGNORECASE | re.ASCII
)
_SELF_POLICY = re.compile(
    r'I grant ([\w-]+) permission to change their own policy', re.IGNORECASE | re.ASCII
)


def grant_record(message, directory, *, owner_proof_verified):
    """Resolve a verified command against the current canonical directory."""
    if not _PREFIX.match(message):
        return None
    if owner_proof_verified is not True:
        raise GrantCommandError('A verified owner grant is required.')

    communication = _COMMUNICATION.fullmatch(message.strip())
    if communication:
        request = operations_request(message, directory, authenticated_owner=True)
        return {
            'capability': 'communicate',
            'memberId': request['memberId'],
            'sessionId': request['sessionId'],
            'recipientSessionId': request['recipientSessions'][0],
        }

    for pattern, capability in ((_ENROLL, 'enroll'), (_SELF_POLICY, 'self-policy')):
        match = pattern.fullmatch(message.strip())
        if match:
            matches = [
                row for row in directory['rosterBindings']
                if row['memberId'].casefold() == match[1].casefold()
            ]
            if len(matches) != 1:
                raise GrantCommandError(f'No unique active Crew member matches {match[1]}.')
            member = matches[0]
            return {
                'capability': capability,
                'memberId': member['memberId'],
                'sessionId': member['sessionId'],
            }

    raise GrantCommandError('Specify enrollment, a self-policy change, or a communication recipient.')


def grant_applies(record, directory, *, member_id, session_id, capability, recipient_session_id=None):
    """Check a stored, unrevoked grant against the authenticated actor and live bindings."""
    if (record['memberId'], record['sessionId'], record['capability']) != (
        member_id, session_id, capability
    ):
        return False
    bindings = directory['rosterBindings']
    if sum(row['memberId'] == member_id and row['sessionId'] == session_id for row in bindings) != 1:
        return False
    if capability == 'communicate':
        return (
            recipient_session_id is not None
            and record['recipientSessionId'] == recipient_session_id
            and sum(row['sessionId'] == recipient_session_id for row in bindings) == 1
        )
    return capability in ('enroll', 'self-policy') and recipient_session_id is None
