"""Attest an existing native session for delegated Crew enrollment."""

import argparse
import json
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from crew_grant_proof import signing_payload

NAMESPACE = 'fmvision-crew-enrollment-target-v1'


def attest(call, *, session_id, enroller_session_id, server, account, codex_home,
           member_id, name, signing_key):
    for session in (session_id, enroller_session_id):
        if str(uuid.UUID(session)) != session:
            raise ValueError('Use canonical native session IDs.')
    thread = call('thread/read', {'threadId': session_id, 'includeTurns': False})['thread']
    if (thread.get('id') != session_id or thread.get('archived')
            or 'archived_sessions' in Path(thread.get('path') or '').parts):
        raise ValueError('The native daemon did not verify a current, unarchived session.')
    proof = {
        'sessionId': session_id, 'serverId': server, 'accountId': account,
        'codexHome': str(codex_home), 'enrollerSessionId': enroller_session_id,
        'memberId': member_id, 'name': name, 'expiresAt': int(time.time()) + 240,
    }
    with tempfile.TemporaryDirectory(prefix='crew-target-proof-') as tmp:
        payload = Path(tmp) / 'target.json'
        payload.write_bytes(signing_payload(proof))
        subprocess.run(
            ['ssh-keygen', '-Y', 'sign', '-f', str(signing_key), '-n', NAMESPACE, str(payload)],
            check=True, timeout=180,
        )
        proof['signature'] = payload.with_suffix('.json.sig').read_text(encoding='ascii')
    return proof


def main():
    from cli.local_codex import DaemonRPC

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--session-id', required=True)
    parser.add_argument('--enroller-session-id', required=True)
    parser.add_argument('--member-id', required=True)
    parser.add_argument('--name', required=True)
    parser.add_argument('--server', required=True)
    parser.add_argument('--account', required=True)
    parser.add_argument('--codex-home', required=True, type=Path)
    parser.add_argument('--signing-key', required=True, type=Path)
    args = parser.parse_args()
    home = args.codex_home.expanduser().resolve(strict=True)
    with DaemonRPC(home).connection() as call:
        result = attest(
            call, session_id=args.session_id, enroller_session_id=args.enroller_session_id,
            server=args.server, account=args.account, codex_home=home, member_id=args.member_id,
            name=args.name, signing_key=args.signing_key,
        )
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
