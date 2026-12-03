"""HTTP routes for actions authorized by session-bound Crew grants."""

import asyncio
import json
import sqlite3

from aiohttp import web

from crew_grant_command import GrantCommandError
from crew_grant_enrollment import enroll_existing
from crew_grant_member_proof import verify_member_action
from crew_grant_self_policy import narrow_recipients


def install_member_actions(app, *, db, read_directory, member_signers, verify_target, publish_roster):
    async def act(request):
        length = request.content_length
        if length is None or not 0 < length <= 16384:
            raise web.HTTPBadRequest(text='A bounded signed Crew action is required.')
        try:
            raw = await asyncio.wait_for(request.content.readexactly(length), 5)
            envelope = json.loads(raw)
        except (ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            raise web.HTTPBadRequest(text='Invalid signed Crew action.') from None

        def current(connection):
            directory = read_directory(connection)
            if directory['revision'] != envelope['revision']:
                raise GrantCommandError('The signed Crew directory revision changed.')
            return directory

        try:
            with db:
                db.execute('BEGIN')
                directory = read_directory(db)
            actor = verify_member_action(envelope, directory, member_signers)
            args = envelope['arguments']
            if envelope['operation'] == 'read-revision':
                result = {'revision': directory['revision']}
            elif envelope['operation'] == 'self-policy':
                if args.keys() != {'recipientSessions'}:
                    raise GrantCommandError('Specify only the retained recipient sessions.')
                result = narrow_recipients(
                    db, read_directory=current, actor=actor,
                    recipient_sessions=args['recipientSessions'],
                )
            else:
                if args.keys() != {'memberId', 'name', 'targetProof'}:
                    raise GrantCommandError('Specify a member ID, name, and target session proof.')
                target = verify_target(args['targetProof'], envelope)
                result = enroll_existing(
                    db, read_directory=current, actor=actor, verified_target=target,
                    member_id=args['memberId'], name=args['name'],
                    publish_roster=publish_roster,
                )
        except GrantCommandError as error:
            raise web.HTTPForbidden(text=str(error)) from None
        except sqlite3.Error:
            raise web.HTTPServiceUnavailable(text='Crew policy storage is unavailable.') from None
        return web.json_response(result, headers={'Cache-Control': 'no-store'})

    app.router.add_post('/v1/vmfactory/operations/member-actions', act)
