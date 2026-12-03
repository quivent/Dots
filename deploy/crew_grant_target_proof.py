"""Verify a connector attestation for an incoming native session."""

import hashlib
import json
import time
import uuid

from crew_grant_command import GrantCommandError
from crew_grant_proof import verify_signature


def target_verifier(allowed_signers):
    def verify(proof, action):
        binding_fields = ('sessionId', 'serverId', 'accountId', 'codexHome')
        fields = {*binding_fields, 'enrollerSessionId', 'memberId', 'name', 'expiresAt', 'signature'}
        if not isinstance(proof, dict) or proof.keys() != fields:
            raise GrantCommandError('An exact connector attestation is required.')
        args = action['arguments']
        now = time.time()
        signature = proof['signature']
        try:
            exact = (
                isinstance(proof['sessionId'], str)
                and str(uuid.UUID(proof['sessionId'])) == proof['sessionId']
            )
        except ValueError:
            exact = False
        if (
            not exact or not all(isinstance(proof[key], str) and 1 <= len(proof[key]) <= 1024
                                 and proof[key].isprintable() for key in binding_fields)
            or proof['enrollerSessionId'] != action['sessionId']
            or proof['memberId'] != args['memberId'] or proof['name'] != args['name']
            or type(proof['expiresAt']) is not int or not now < proof['expiresAt'] <= now + 300
            or not isinstance(signature, str) or len(signature) > 4096 or not signature.isascii()
        ):
            raise GrantCommandError('The connector attestation is invalid, stale, or names another enrollment.')
        placement = [proof[key] for key in binding_fields[1:]]
        digest = hashlib.sha256(json.dumps(placement, separators=(',', ':')).encode()).hexdigest()
        verify_signature(proof, allowed_signers, principal='crew-publisher-' + digest,
                         namespace='fmvision-crew-enrollment-target-v1')
        return {key: proof[key] for key in binding_fields}

    return verify
