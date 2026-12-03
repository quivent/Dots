"""Transactional writer for owner-authorized Crew grants."""

import hashlib
import json

from crew_grant_command import GrantCommandError
from crew_grant_proof import verify_grant


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'))


def migrate(db):
    db.execute('''
        CREATE TABLE IF NOT EXISTS crew_grant_receipts (
            request_id TEXT PRIMARY KEY,
            proof_hash TEXT NOT NULL,
            receipt TEXT NOT NULL
        )
    ''')


def issue_grant(db, envelope, allowed_signers, *, read_directory, write_grant,
                verify=verify_grant):
    """Issue through the canonical writer on the same SQLite connection.

    read_directory returns the current revision and session bindings.
    write_grant applies the verified capability and returns its receipt data.
    Neither callback may commit independently.
    """
    if not isinstance(envelope, dict) or not isinstance(envelope.get('requestId'), str):
        raise GrantCommandError('A signed grant request ID is required.')
    request_id = envelope['requestId']
    proof_hash = hashlib.sha256(_json(envelope).encode()).hexdigest()

    db.execute('BEGIN IMMEDIATE')
    try:
        prior = db.execute(
            'SELECT proof_hash, receipt FROM crew_grant_receipts WHERE request_id=?',
            (request_id,),
        ).fetchone()
        if prior:
            if prior[0] != proof_hash:
                raise GrantCommandError('Grant request ID already belongs to another proof.')
            result = json.loads(prior[1])
        else:
            directory = read_directory(db)
            grant = verify(envelope, directory, allowed_signers)
            result = write_grant(db, grant, directory)
            db.execute(
                'INSERT INTO crew_grant_receipts VALUES (?,?,?)',
                (request_id, proof_hash, _json(result)),
            )
        db.commit()
        return result
    except BaseException:
        db.rollback()
        raise
