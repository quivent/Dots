"""Authenticated HTTP entry point for signed Crew grant commands."""

import asyncio
import json
import sqlite3
from functools import partial
from pathlib import Path

from aiohttp import web

from crew_grant_command import GrantCommandError
from crew_grant_policy import write_policy_grant
from crew_grant_writer import issue_grant, migrate


def install_crew_grants(app, viewer_access, *, db, read_directory, allowed_signers, apply_communication=None):
    migrate(db)
    db.commit()

    def submit(envelope):
        if not Path(allowed_signers).is_file():
            raise web.HTTPServiceUnavailable(text='Crew owner signing has not been configured.')
        return issue_grant(
            db, envelope, allowed_signers,
            read_directory=read_directory,
            write_grant=partial(write_policy_grant, apply_communication=apply_communication),
        )

    app['crew_grant_submit'] = submit

    async def issue(request):
        access = await viewer_access(request)
        if access is None or not access.owner:
            raise web.HTTPForbidden(text='An owner connection is required.')
        if not Path(allowed_signers).is_file():
            raise web.HTTPServiceUnavailable(text="Crew owner signing has not been configured.")
        length = request.content_length
        if length is None or not 0 < length <= 8192:
            raise web.HTTPBadRequest(text='A bounded signed grant is required.')
        try:
            raw = await asyncio.wait_for(request.content.readexactly(length), 5)
            envelope = json.loads(raw)
        except (ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            raise web.HTTPBadRequest(text='Invalid signed grant JSON.') from None
        try:
            receipt = submit(envelope)
        except GrantCommandError as error:
            raise web.HTTPBadRequest(text=str(error)) from None
        except sqlite3.Error:
            raise web.HTTPServiceUnavailable(text='Crew policy storage is unavailable.') from None
        return web.json_response(receipt, headers={'Cache-Control': 'no-store'})

    async def current(request):
        access = await viewer_access(request)
        if access is None or not access.owner:
            raise web.HTTPForbidden(text='An owner connection is required.')
        try:
            with db:
                db.execute('BEGIN')
                revision = read_directory(db)['revision']
        except (sqlite3.Error, ValueError, KeyError):
            raise web.HTTPServiceUnavailable(text='Crew policy storage is unavailable.') from None
        return web.json_response({'revision': revision}, headers={'Cache-Control': 'no-store'})

    app.router.add_get('/v1/vmfactory/operations/grants', current)
    app.router.add_post('/v1/vmfactory/operations/grants', issue)
