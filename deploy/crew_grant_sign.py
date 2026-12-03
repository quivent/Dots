"""Sign and submit a Crew grant using an operator-controlled SSH signing key."""

import argparse
import asyncio
import json
import os
import subprocess
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from crew_grant_proof import NAMESPACE


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


async def submit_in_chat(socket, agent, envelope):
    request_id = envelope['requestId']
    await socket.send_json({
        'type': 'request', 'id': request_id, 'operation': 'send', 'agentId': agent,
        'body': {
            'request_id': request_id, 'idempotency_token': request_id, 'work_approved': True,
            'content': {'text': envelope['message'], 'attachments': []},
            'grantProof': envelope,
        },
    })
    while True:
        result = await socket.receive_json()
        if result.get('type') != 'rpcResult' or result.get('id') != request_id:
            continue
        body = result.get('body', {})
        if result.get('status') != 200 or 'grantReceipt' not in body:
            raise ValueError(body.get('error', 'Crew did not return a grant receipt.'))
        return body['grantReceipt']


async def _chat(origin, token, agent, envelope):
    import aiohttp

    timeout = aiohttp.ClientTimeout(total=20)
    async with aiohttp.ClientSession(timeout=timeout) as client:
        async with client.ws_connect(
            'wss://' + urlsplit(origin).netloc + '/v1/vmfactory/connect',
            headers={'Authorization': 'Bearer ' + token}, compress=15,
            max_msg_size=16 * 1024 * 1024,
        ) as socket:
            return await asyncio.wait_for(submit_in_chat(socket, agent, envelope), 20)


def endpoint_for(origin):
    url = urlsplit(origin)
    if (url.scheme != 'https' or not url.hostname or url.username or url.password
            or url.path not in ('', '/') or url.query or url.fragment):
        raise ValueError('Supply the HTTPS Crew service origin.')
    return origin.rstrip('/') + '/v1/vmfactory/operations/grants'


def submit(origin, token, signing_key, message, *, agent=None, save_request=None):
    endpoint = endpoint_for(origin)
    headers = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}
    opener = urllib.request.build_opener(NoRedirect())
    with opener.open(urllib.request.Request(endpoint, headers=headers), timeout=15) as response:
        revision = json.load(response)['revision']

    envelope = {
        'message': message, 'revision': revision,
        'requestId': str(uuid.uuid4()), 'expiresAt': int(time.time()) + 240,
    }
    with tempfile.TemporaryDirectory(prefix='crew-owner-grant-') as tmp:
        payload = Path(tmp) / 'command.json'
        payload.write_text(json.dumps(envelope, sort_keys=True, separators=(',', ':')))
        subprocess.run(
            ['ssh-keygen', '-Y', 'sign', '-f', str(signing_key), '-n', NAMESPACE, str(payload)],
            check=True, timeout=180,
        )
        envelope['signature'] = payload.with_suffix('.json.sig').read_text(encoding='ascii')

    if save_request is not None:
        fd = os.open(save_request, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as handle:
            json.dump({'origin': origin, 'agent': agent, 'envelope': envelope}, handle)
            handle.flush()
            os.fsync(handle.fileno())
    return submit_envelope(origin, token, envelope, agent=agent)


def submit_envelope(origin, token, envelope, *, agent=None):
    endpoint = endpoint_for(origin)
    if agent:
        return asyncio.run(_chat(origin, token, agent, envelope))
    headers = {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}
    request = urllib.request.Request(endpoint, data=json.dumps(envelope).encode(), headers=headers)
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=15) as response:
        return json.load(response)


def recover(path, origin, token):
    with path.open('rb') as handle:
        if os.fstat(handle.fileno()).st_mode & 0o077:
            raise ValueError('Use a private saved grant request.')
        saved = json.loads(handle.read(8193))
    if saved['origin'] != origin:
        raise ValueError('The saved request belongs to a different Crew service.')
    return submit_envelope(origin, token, saved['envelope'], agent=saved['agent'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--origin', required=True)
    parser.add_argument('--token-file', type=Path, required=True)
    parser.add_argument('--signing-key', type=Path)
    parser.add_argument('--save-request', type=Path)
    parser.add_argument('--retry-request', type=Path)
    parser.add_argument('--agent', help='Submit through this Crew conversation via the chat gateway.')
    parser.add_argument('message', nargs='?')
    args = parser.parse_args()
    if args.token_file.stat().st_mode & 0o077:
        parser.error('Use a private owner token file.')
    token = args.token_file.read_text().strip()
    if args.retry_request:
        if any((args.message, args.signing_key, args.agent, args.save_request)):
            parser.error('Retry uses the original saved command and conversation.')
        print(json.dumps(recover(args.retry_request, args.origin, token), indent=2))
        return
    if not args.signing_key or not args.message:
        parser.error('Provide a signing key and an I grant command.')
    if not args.message.lower().startswith('i grant ') or len(args.message) > 512:
        parser.error('Enter one explicit I grant command up to 512 characters.')
    print(json.dumps(submit(
        args.origin, token, args.signing_key, args.message, agent=args.agent,
        save_request=args.save_request,
    ), indent=2))


if __name__ == '__main__':
    main()
