"""Exercise signed owner grants and delegated actions through HTTP."""

import hashlib
import json
import sqlite3
import subprocess
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from crew_grant_member_client import sign_action
from crew_grant_member_routes import install_member_actions
from crew_grant_proof import NAMESPACE as OWNER_NAMESPACE, signing_payload
from crew_grant_routes import install_crew_grants
from crew_grant_target_proof import target_verifier


class GrantFlow(unittest.IsolatedAsyncioTestCase):
    async def test_owner_grant_to_delegated_enrollment(self):
        with tempfile.TemporaryDirectory() as tmp, sqlite3.connect(':memory:') as db:
            root = Path(tmp)
            reed, incoming = (str(uuid.uuid4()) for _ in range(2))
            placement = ['mac', 'primary', '/fixture/home']
            placement_id = hashlib.sha256(
                json.dumps(placement, separators=(',', ':')).encode()
            ).hexdigest()

            def identity(label, principal):
                key = root / label
                subprocess.run(
                    ['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True,
                )
                allowed = root / (label + '.allowed')
                allowed.write_text(principal + ' ' + key.with_suffix('.pub').read_text())
                return key, allowed

            owner, owner_allowed = identity('owner', 'crew-owner')
            member, member_allowed = identity('member', 'crew-session-' + reed)
            connector, connector_allowed = identity('connector', 'crew-publisher-' + placement_id)

            def sign(label, key, namespace, **fields):
                path = root / label
                fields['expiresAt'] = int(time.time()) + 60
                path.write_bytes(signing_payload(fields))
                subprocess.run(
                    ['ssh-keygen', '-Y', 'sign', '-f', str(key), '-n', namespace, str(path)],
                    check=True, capture_output=True,
                )
                fields['signature'] = path.with_suffix('.sig').read_text()
                return fields

            db.execute('CREATE TABLE coordination_policy(id INTEGER PRIMARY KEY,payload TEXT,revision INTEGER)')
            db.execute('INSERT INTO coordination_policy VALUES(1,?,1)', ('{"version":1}',))
            db.execute('CREATE TABLE records(key TEXT PRIMARY KEY,payload TEXT)')
            db.execute('INSERT INTO records VALUES(?,?)', ('roster', json.dumps(
                {'crew': [{'id': 'reed', 'sessionId': reed}]},
            )))

            def directory(connection):
                rev = connection.execute('SELECT revision FROM coordination_policy').fetchone()[0]
                raw = connection.execute("SELECT payload FROM records WHERE key='roster'").fetchone()[0]
                return {
                    'revision': hashlib.sha256((str(rev) + raw).encode()).hexdigest(),
                    'databaseRevision': rev,
                    'rosterBindings': [
                        {'memberId': m['id'], 'sessionId': m['sessionId']} for m in json.loads(raw)['crew']
                    ],
                }

            async def access(request):
                return SimpleNamespace(owner=request.headers.get('X-Test-Owner') == 'yes')

            app = web.Application()
            install_crew_grants(app, access, db=db, read_directory=directory,
                                allowed_signers=owner_allowed)
            install_member_actions(app, db=db, read_directory=directory, member_signers=member_allowed,
                                   verify_target=target_verifier(connector_allowed))
            async with TestClient(TestServer(app)) as client:
                grants = '/v1/vmfactory/operations/grants'
                actions = '/v1/vmfactory/operations/member-actions'
                headers = {'X-Test-Owner': 'yes'}
                initial = await client.get(grants, headers=headers)
                envelope = sign('grant', owner, OWNER_NAMESPACE,
                                message='I grant Reed permission to enroll Crew members',
                                requestId=str(uuid.uuid4()), revision=(await initial.json())['revision'])
                new = {'memberId': 'new', 'name': 'New'}
                proof = sign('target', connector, 'fmvision-crew-enrollment-target-v1', **new,
                             sessionId=incoming, serverId=placement[0], accountId=placement[1],
                             codexHome=placement[2], enrollerSessionId=reed)
                arguments = dict(new, targetProof=proof)
                before = sign_action(member, operation='enroll', arguments=arguments,
                                     session_id=reed, revision=directory(db)['revision'])
                self.assertEqual((await client.post(actions, json=before)).status, 403)
                self.assertEqual((await client.post(grants, json=envelope)).status, 403)
                self.assertEqual((await client.post(grants, json=envelope, headers=headers)).status, 200)
                discovery = sign_action(member, operation='read-revision', arguments={},
                                        session_id=reed, revision=None)
                bad_discovery = dict(discovery, sessionId=incoming)
                self.assertEqual((await client.post(actions, json=bad_discovery)).status, 403)
                response = await client.post(actions, json=discovery)
                self.assertEqual(response.status, 200)
                discovered = (await response.json())['revision']
                self.assertEqual(discovered, directory(db)['revision'])
                current = sign_action(member, operation='enroll', arguments=arguments,
                                      session_id=reed, revision=discovered)
                self.assertEqual((await client.post(actions, json=before)).status, 403)
                result = await client.post(actions, json=current)
                self.assertEqual(result.status, 200, await result.text())
                self.assertEqual((await result.json())['member']['sessionId'], incoming)
                self.assertEqual((await client.post(actions, json=current)).status, 403)
                self.assertEqual(len(directory(db)['rosterBindings']), 2)


if __name__ == '__main__':
    unittest.main()
