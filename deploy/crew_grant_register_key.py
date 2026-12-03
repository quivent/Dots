"""Register an explicitly trusted public key for one Crew grant principal."""

import argparse
import base64
import binascii
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid


TRUST_ROOT = Path('/etc/dots-hub')


def canonical_uuid(value):
    if str(uuid.UUID(value)) != value:
        raise ValueError('Use the exact canonical Crew UUID.')
    return value


def target(root, kind, binding):
    if kind == 'owner' and not binding:
        return root / 'crew-grant-allowed-signers', 'crew-owner'
    if kind == 'device' and len(binding) == 1:
        return root / 'crew-grant-devices' / canonical_uuid(binding[0]), 'crew-owner'
    if kind == 'member' and len(binding) == 1:
        return root / 'crew-member-allowed-signers', 'crew-session-' + canonical_uuid(binding[0])
    if kind == 'connector' and len(binding) == 3:
        if any(not value or len(value) > 1024 or not value.isprintable() for value in binding):
            raise ValueError('Supply the exact connector server, account and Codex home.')
        digest = hashlib.sha256(json.dumps(binding, separators=(',', ':')).encode()).hexdigest()
        return root / 'crew-publisher-allowed-signers', 'crew-publisher-' + digest
    raise ValueError('Invalid binding for the selected key type.')


def register(root, kind, binding, key):
    fields = key.strip().split(maxsplit=2)
    if len(fields) < 2 or fields[0] not in ('ssh-ed25519', 'ecdsa-sha2-nistp256'):
        raise ValueError('Supply one Ed25519 or P-256 OpenSSH public key.')
    algorithm, encoded = fields[:2]
    try:
        base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as error:
        raise ValueError('Invalid OpenSSH public key encoding.') from error

    destination, principal = target(root, kind, binding)
    line = f'{principal} {algorithm} {encoded}'
    info = subprocess.run(
        ['ssh-keygen', '-l', '-f', '/dev/stdin'],
        input=f'{algorithm} {encoded}\n', text=True, capture_output=True, check=False,
    )
    if info.returncode:
        raise ValueError('OpenSSH rejected the supplied public key.')

    destination.parent.mkdir(mode=0o755, exist_ok=True)
    with (root / '.crew-grant-key-registration.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        previous = destination.read_text().splitlines() if destination.exists() else []
        if line not in previous:
            if any(row.split()[:1] == [principal] for row in previous):
                raise ValueError('This principal already has a different trusted key.')
            with tempfile.NamedTemporaryFile(mode='w', dir=destination.parent, delete=False) as staged:
                try:
                    staged.write('\n'.join([*previous, line]) + '\n')
                    staged.flush()
                    os.fsync(staged.fileno())
                    os.fchmod(staged.fileno(), 0o644)
                    os.replace(staged.name, destination)
                finally:
                    Path(staged.name).unlink(missing_ok=True)
    return info.stdout.split()[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--public-key', type=Path, required=True)
    parser.add_argument('kind', choices=('owner', 'device', 'member', 'connector'))
    parser.add_argument('binding', nargs='*', help='Device UUID, native session UUID, or server account home')
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error('Run through the existing hub administrator account.')
    try:
        with args.public_key.open(encoding='ascii') as handle:
            key = handle.read(4097)
        if len(key) > 4096 or len(key.strip().splitlines()) != 1:
            raise ValueError('Supply exactly one OpenSSH public key line.')
        print(register(TRUST_ROOT, args.kind, args.binding, key))
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
