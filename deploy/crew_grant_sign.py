"""Sign and submit a Crew grant using an operator-controlled SSH signing key."""

import argparse
import asyncio
import json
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


def submit(origin, token, signing_key, message, *, agent=None):
    url = urlsplit(origin)
    if (url.scheme != 'https' or not url.hostname or url.username or url.password
            or url.path not in ('', '/') or url.query or url.fragment):
        raise ValueError('Supply the HTTPS Crew service origin.')
    endpoint = origin.rstrip('/') + '/v1/vmfactory/operations/grants'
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

    if agent:
        return asyncio.run(_chat(origin, token, agent, envelope))
    request = urllib.request.Request(endpoint, data=json.dumps(envelope).encode(), headers=headers)
    with opener.open(request, timeout=15) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--origin', required=True)
    parser.add_argument('--token-file', type=Path, required=True)
    parser.add_argument('--signing-key', type=Path, required=True)
    parser.add_argument('--agent', help='Submit through this Crew conversation via the chat gateway.')
    parser.add_argument('message')
    args = parser.parse_args()
    if args.token_file.stat().st_mode & 0o077:
        parser.error('Use a private owner token file.')
    if not args.message.lower().startswith('i grant ') or len(args.message) > 512:
        parser.error('Enter one explicit I grant command up to 512 characters.')
    print(json.dumps(submit(
        args.origin, args.token_file.read_text().strip(), args.signing_key, args.message, agent=args.agent,
    ), indent=2))


if __name__ == '__main__':
    main()
