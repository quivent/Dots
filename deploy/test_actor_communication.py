import asyncio
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid
from unittest.mock import AsyncMock, patch

from aiohttp.test_utils import TestClient, TestServer
import actor_communication as actors
import vmfactory_hub as hub


class Fixture:
    def prepare(self, root):
        self.root = Path(root)
        self.policy = self.root/'policy.json'
        self.policy.write_text(json.dumps({'schema':'vmfactory.crew-communication-policy/2',
            'directionAgentId':'ivo','directionNativeSessionId':'ivo-session','applicationTeamId':'applications'}))
        self.roster = {'crew':[{'id':name,'sessionId':name+'-session',
            'teamId':'applications' if name in ('ivo','nolan','mira') else 'artists'}
            for name in ('ivo','aven','nolan','mira','artist')], 'coordinatorSessionId':'aven-session'}
        self.agents = {r['id']:{'nativeSessionId':r['sessionId'],
            'sessionLoaded':True,'capabilities':{'boundInput':True,'inspect':True}} for r in self.roster['crew']}
        self.credentials = {name:{'agentId':name,'nativeSessionId':name+'-session',
            'grant':'application-directions' if name=='ivo' else 'coordinator' if name=='aven' else 'coordinator-reply'}
            for name in ('ivo','aven','nolan','mira','artist')}
        self.registry = self.root/'registry.json'
        self.registry.write_text(json.dumps({hashlib.sha256(name.encode()).hexdigest():
            dict(value,purpose='crew-actor') for name,value in self.credentials.items()}))


class PolicyTests(Fixture, unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.prepare(self.tmp.name)
        self.db = sqlite3.connect(':memory:')
        self.service = actors.ActorCommunication(self.db,self.policy)

    def tearDown(self):
        self.db.close();self.tmp.cleanup()

    def decision(self, sender, target, expected=None):
        return self.service.decision(self.credentials[sender],target,expected or target+'-session',self.roster,self.agents)[0]

    def reserve(self, sender, target, identity=None):
        return self.service.reserve(identity or str(uuid.uuid4()),self.credentials[sender],target,
            target+'-session',self.roster,self.agents)

    def test_actor_auth_is_separate_from_owner_or_publisher(self):
        self.assertEqual(actors.actor_credential('ivo',self.registry),self.credentials['ivo'])
        self.assertIsNone(actors.actor_credential('owner-token',self.registry))
        self.assertIsNone(actors.actor_credential('publisher-token',self.registry))

    def test_only_current_team_from_metadata_not_a_fixed_trio(self):
        self.assertTrue(self.decision('ivo','nolan'))
        self.assertTrue(self.decision('ivo','mira'))
        self.assertFalse(self.decision('ivo','artist'))
        self.roster['crew'].append({'id':'new-engineer','sessionId':'new-session','teamId':'applications'})
        self.agents['new-engineer']={'nativeSessionId':'new-session'}
        self.assertTrue(self.service.decision(self.credentials['ivo'],'new-engineer','new-session',self.roster,self.agents)[0])
        next(r for r in self.roster['crew'] if r['id']=='nolan')['teamId']='other'
        self.assertFalse(self.decision('ivo','nolan'))

    def test_ivo_directions_never_create_reply_allowance(self):
        self.reserve('ivo','nolan')
        self.assertEqual(self.db.execute('SELECT count(*) FROM crew_reply_allowance').fetchone()[0],0)
        self.assertFalse(self.decision('nolan','ivo'))
        self.assertFalse(self.decision('nolan','aven'))

    def test_coordinator_handoff_and_single_reply_remain(self):
        self.reserve('aven','nolan')
        self.assertTrue(self.decision('nolan','aven'))
        self.assertFalse(self.decision('nolan','ivo'))
        self.reserve('nolan','aven')
        self.assertFalse(self.decision('nolan','aven'))
        self.assertTrue(self.decision('aven','ivo'))
        self.assertTrue(self.decision('ivo','aven'))

    def test_repeated_handoffs_do_not_bank_reply_tokens(self):
        self.reserve('aven','nolan');self.reserve('aven','nolan')
        self.reserve('nolan','aven')
        with self.assertRaises(actors.CommunicationDenied):self.reserve('nolan','aven')

    def test_duplicate_actor_request_cannot_replay(self):
        identity=str(uuid.uuid4());self.reserve('ivo','nolan',identity)
        with self.assertRaises(actors.CommunicationDenied):self.reserve('ivo','nolan',identity)

    def test_lifecycle_omission_and_rebinding_fail_closed(self):
        person=next(r for r in self.roster['crew'] if r['id']=='nolan')
        person['lifecycle']='onHold';self.assertFalse(self.decision('ivo','nolan'))
        person['lifecycle']='active';self.assertFalse(self.decision('ivo','nolan','old-native-session'))
        self.roster['crew'].remove(person);self.assertFalse(self.decision('ivo','nolan'))

    def test_inherited_or_client_claimed_identity_cannot_grant_rights(self):
        fake=dict(self.credentials['nolan'],grant='application-directions')
        with self.assertRaises(actors.CommunicationDenied):self.service.principal(fake,self.roster,self.agents)
        self.agents['ivo']['nativeSessionId']='old-child-session'
        with self.assertRaises(actors.CommunicationDenied):self.decision('ivo','nolan')


class RouteTests(Fixture, unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.prepare(self.tmp.name)
        app=hub.application(self.root/'state.sqlite')
        app['state'].communication=actors.ActorCommunication(app['state'].db,self.policy)
        app['state'].notifications.config=self.root/'no-apns-config'
        app['state'].publish({'roster':self.roster,'agents':self.agents})
        self.client=TestClient(TestServer(app))
        self.auth=patch('vmfactory_hub.viewer_authorized',new=AsyncMock(side_effect=lambda r:r.headers.get('Authorization')=='Bearer owner'))
        self.actor=patch('vmfactory_hub.actor_credential',side_effect=lambda token:actors.actor_credential(token,self.registry))
        self.publisher=patch('vmfactory_hub.publisher_scope',side_effect=lambda token:{'agents':list(self.agents),'metadata':True} if token=='publisher' else None)
        self.auth.start();self.actor.start();self.publisher.start();await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close();self.auth.stop();self.actor.stop();self.publisher.stop();self.tmp.cleanup()

    async def connect(self, token, role='actor'):
        ws=await self.client.ws_connect('/v1/vmfactory/connect?role='+role,headers={'Authorization':'Bearer '+token})
        self.assertEqual((await ws.receive_json())['type'],'ready');return ws

    def request(self,target,**extra):
        identity=str(uuid.uuid4())
        return dict({'type':'request','id':identity,'operation':'send','agentId':target,
            'expectedNativeSessionId':target+'-session','body':{'request_id':identity,'idempotency_token':identity,
            'work_approved':True,'content':{'text':'Synthetic isolated fixture; no live recipient','attachments':[]}}},**extra)

    async def test_non_delivering_checks_allow_and_deny_without_messages(self):
        for sender,target,status in [('ivo','nolan',200),('ivo','artist',403),('nolan','ivo',403),('mira','nolan',403)]:
            response=await self.client.post('/v1/vmfactory/communication/authorize',headers={'Authorization':'Bearer '+sender},
                json={'agentId':target,'expectedNativeSessionId':target+'-session'})
            self.assertEqual(response.status,status)
            self.assertFalse((await response.json())['delivered'])
        self.assertEqual(self.client.server.app['state'].requests,{})
        self.assertEqual(self.client.server.app['state'].db.execute('SELECT count(*) FROM crew_direction_attempts').fetchone()[0],0)

    async def test_actor_uses_existing_exact_session_publisher_route(self):
        publisher=await self.connect('publisher','publisher');actor=await self.connect('ivo')
        request=self.request('nolan');await actor.send_json(request)
        forwarded=await asyncio.wait_for(publisher.receive_json(),2)
        self.assertEqual(forwarded['id'],request['id'])
        self.assertEqual(forwarded['senderActor'],self.credentials['ivo'])
        self.assertIn('Authenticated crew message from ivo',forwarded['body']['content']['text'])
        self.assertTrue(forwarded['body']['content']['text'].endswith(request['body']['content']['text']))
        await publisher.send_json({'type':'rpcResult','id':request['id'],'status':200,'body':{'accepted':True}})
        self.assertEqual((await actor.receive_json())['status'],200)
        await actor.send_json(self.request('artist'))
        self.assertEqual((await actor.receive_json())['status'],403)
        await publisher.close();await actor.close()

    async def test_team_reply_and_actor_impersonation_denied(self):
        team=await self.connect('nolan');await team.send_json(self.request('ivo'))
        self.assertEqual((await team.receive_json())['status'],403)
        lead=await self.connect('ivo');await lead.send_json(self.request('nolan',actorId='aven'))
        self.assertEqual((await lead.receive_json())['status'],403)
        await lead.send_json(dict(self.request('nolan'),operation='inspect',body={}))
        self.assertEqual((await lead.receive_json())['status'],403)
        await team.close();await lead.close()

    async def test_owner_channel_preserved_actor_cannot_read_owner_history(self):
        response=await self.client.get('/v1/vmfactory/snapshot',headers={'Authorization':'Bearer owner'})
        self.assertEqual(response.status,200)
        response=await self.client.get('/v1/vmfactory/snapshot',headers={'Authorization':'Bearer ivo'})
        self.assertEqual(response.status,401)
        actor=await self.connect('ivo')
        self.assertEqual(len(self.client.server.app['state'].clients),0)
        await actor.close()

    async def test_revocation_effective_before_next_request(self):
        actor=await self.connect('ivo');self.registry.write_text('{}')
        await actor.send_json(self.request('nolan'))
        self.assertEqual((await actor.receive_json())['status'],403)
        await actor.close()


if __name__=='__main__':unittest.main()
