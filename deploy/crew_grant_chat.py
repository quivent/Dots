"""Recognize signed Crew grant commands at the shared conversation ingress."""

from crew_grant_command import GrantCommandError, _PREFIX


def chat_grant(message, envelope, *, authenticated_owner, submit):
    if not _PREFIX.match(message):
        if envelope is not None:
            raise GrantCommandError('A grant proof must accompany an I grant command.')
        return None
    if not authenticated_owner:
        raise GrantCommandError('Only the authenticated owner can issue Crew grants.')
    if not isinstance(envelope, dict) or envelope.get('message') != message:
        raise GrantCommandError('This grant requires an owner signature for the exact command.')
    return submit(envelope)
