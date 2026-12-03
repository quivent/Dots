"""Execute a delegated Crew action with an exact session signing key."""

import argparse
import json
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener

from crew_grant_member_proof import NAMESPACE
from crew_grant_proof import signing_payload
from crew_grant_sign import NoRedirect


def sign_action(signing_key, *, session_id, revision, operation, arguments):
    envelope = {
        'sessionId': session_id, 'revision': revision,
        'operation': operation, 'arguments': arguments,
        'expiresAt': int(time.time()) + 240,
    }
    with tempfile.TemporaryDirectory(prefix='crew-member-action-') as tmp:
        payload = Path(tmp) / 'action.json'
        payload.write_bytes(signing_payload(envelope))
        subprocess.run(
            ['ssh-keygen', '-Y', 'sign', '-f', str(signing_key), '-n', NAMESPACE, str(payload)],
            check=True, timeout=180,
        )
        envelope['signature'] = payload.with_suffix('.json.sig').read_text(encoding='ascii')
    return envelope


def submit(origin, envelope):
    url = urlsplit(origin)
    if (url.scheme != 'https' or not url.hostname or url.username or url.password
            or url.path not in ('', '/') or url.query or url.fragment):
        raise ValueError('Supply the HTTPS Crew service origin.')
    endpoint = origin.rstrip('/') + '/v1/vmfactory/operations/member-actions'
    request = Request(endpoint, data=json.dumps(envelope).encode(),
                      headers={'Content-Type': 'application/json'})
    with build_opener(NoRedirect()).open(request, timeout=15) as response:
        return json.load(response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--origin', required=True)
    parser.add_argument('--signing-key', type=Path, required=True)
    parser.add_argument('--session-id', required=True)
    parser.add_argument('--revision', help='Use an already observed Crew revision.')
    parser.add_argument('--arguments', type=Path, required=True)
    parser.add_argument('operation', choices=['enroll', 'self-policy'])
    args = parser.parse_args()
    with args.arguments.open('rb') as handle:
        raw = handle.read(16385)
    if len(raw) > 16384:
        parser.error('Arguments exceed the member-action size limit.')
    arguments = json.loads(raw)
    if not isinstance(arguments, dict):
        parser.error('Arguments must be a JSON object.')
    revision = args.revision
    if revision is None:
        revision = submit(args.origin, sign_action(
            args.signing_key, session_id=args.session_id, revision=None,
            operation='read-revision', arguments={},
        ))['revision']
    print(json.dumps(submit(args.origin, sign_action(
        args.signing_key, session_id=args.session_id, revision=revision,
        operation=args.operation, arguments=arguments,
    )), indent=2))


if __name__ == '__main__':
    main()
