"""Authenticated HTTP entry point for signed Crew grant commands."""

import asyncio
import json
import sqlite3
import uuid
from functools import partial
from pathlib import Path

from aiohttp import web

from crew_grant_command import GrantCommandError
from crew_grant_policy import write_policy_grant
from crew_grant_writer import issue_grant, migrate


def install_crew_grants(app, viewer_access, *, db, read_directory, allowed_signers, apply_communication=None, device_signers=None):
    migrate(db)
    db.commit()

    def submit(envelope, signer_file=allowed_signers):
        if not Path(signer_file).is_file():
            raise web.HTTPServiceUnavailable(text='Crew owner signing has not been configured.')
        return issue_grant(
            db, envelope, signer_file,
            read_directory=read_directory,
            write_grant=partial(write_policy_grant, apply_communication=apply_communication),
        )

    app['crew_grant_submit'] = submit

    async def installation(request):
        access = await viewer_access(request)
        if access is None:
            return None
        if access.owner:
            return Path(allowed_signers)
        if device_signers is None or not access.allows('send'):
            return None
        health = request.get('studio_identity_health') or {}
        device = health.get('device_id')
        try:
            if health.get('scope') != 'hosted' or not isinstance(device, str) or str(uuid.UUID(device)) != device:
                return None
        except ValueError:
            return None
        return Path(device_signers) / device

    async def issue(request):
        signer_file = await installation(request)
        if signer_file is None:
            raise web.HTTPForbidden(text='An authorized Crew connection is required.')
        if not signer_file.is_file():
            raise web.HTTPServiceUnavailable(text='Crew owner signing has not been configured for this connection.')
        length = request.content_length
        if length is None or not 0 < length <= 8192:
            raise web.HTTPBadRequest(text='A bounded signed grant is required.')
        try:
            raw = await asyncio.wait_for(request.content.readexactly(length), 5)
            envelope = json.loads(raw)
        except (ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError):
            raise web.HTTPBadRequest(text='Invalid signed grant JSON.') from None
        try:
            receipt = submit(envelope, signer_file)
        except GrantCommandError as error:
            raise web.HTTPBadRequest(text=str(error)) from None
        except sqlite3.Error:
            raise web.HTTPServiceUnavailable(text='Crew policy storage is unavailable.') from None
        return web.json_response(receipt, headers={'Cache-Control': 'no-store'})

    async def current(request):
        if await installation(request) is None:
            raise web.HTTPForbidden(text='An authorized Crew connection is required.')
        try:
            with db:
                db.execute('BEGIN')
                revision = read_directory(db)['revision']
        except (sqlite3.Error, ValueError, KeyError):
            raise web.HTTPServiceUnavailable(text='Crew policy storage is unavailable.') from None
        return web.json_response({'revision': revision}, headers={'Cache-Control': 'no-store'})

    app.router.add_get('/v1/vmfactory/operations/grants', current)
    app.router.add_post('/v1/vmfactory/operations/grants', issue)
