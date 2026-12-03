"""Verify purpose-bound owner signatures before interpreting Crew grants."""

import json
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from crew_grant_command import GrantCommandError, grant_record


NAMESPACE = 'fmvision-crew-grant-v1'


def verify_grant(envelope, directory, allowed_signers, *, now=None):
    """Return verified grant data. The writer must consume requestId atomically."""
    fields = {'message', 'revision', 'requestId', 'expiresAt', 'signature'}
    if not isinstance(envelope, dict) or envelope.keys() != fields:
        raise GrantCommandError('Invalid signed grant envelope.')
    message = envelope['message']
    revision = envelope['revision']
    request_id = envelope['requestId']
    expires = envelope['expiresAt']
    signature = envelope['signature']
    now = time.time() if now is None else now
    try:
        valid_request = isinstance(request_id, str) and str(uuid.UUID(request_id)) == request_id
    except ValueError:
        valid_request = False
    if (
        not valid_request or not isinstance(message, str) or len(message) > 512
        or revision != directory['revision']
        or type(expires) is not int or not now < expires <= now + 300
        or not isinstance(signature, str) or len(signature) > 4096
        or not signature.isascii()
    ):
        raise GrantCommandError('Grant proof is malformed, expired, or targets a stale directory.')
    verify_signature(envelope, allowed_signers, principal='crew-owner', namespace=NAMESPACE)
    record = grant_record(message, directory, owner_proof_verified=True)
    if record is None:
        raise GrantCommandError('The signed message is not a grant command.')
    return {**record, 'requestId': request_id, 'revision': revision}


def signing_payload(envelope):
    return json.dumps(
        {key: value for key, value in envelope.items() if key != 'signature'},
        sort_keys=True, separators=(',', ':'), ensure_ascii=True,
    ).encode()


def verify_signature(envelope, allowed_signers, *, principal, namespace):
    payload = signing_payload(envelope)
    signature = envelope['signature']
    try:
        with tempfile.TemporaryDirectory(prefix='crew-grant-') as directory_name:
            path = Path(directory_name) / 'proof.sig'
            path.write_text(signature, encoding='ascii')
            result = subprocess.run(
                ['ssh-keygen', '-Y', 'verify', '-f', str(allowed_signers),
                 '-I', principal, '-n', namespace, '-s', str(path)],
                input=payload, capture_output=True, timeout=5,
            )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise GrantCommandError('Crew signature verification is unavailable.') from error
    if result.returncode:
        raise GrantCommandError('Crew signature verification failed.')
