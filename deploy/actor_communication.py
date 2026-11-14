"""Authenticated, session-bound crew directions over the existing hub pipeline.

Actor credentials share the publisher registry's revocation/storage mechanism,
but are a separate purpose and cannot publish or use the owner API.
"""
import hashlib
import json
from pathlib import Path
import time


REGISTRY = Path('/etc/dots-hub/vmfactory-publishers.json')
POLICY = Path('/etc/dots-hub/crew-communication-policy.json')


class CommunicationDenied(ValueError):
    pass


def actor_credential(token, path=REGISTRY):
    if not isinstance(token, str) or not token:
        return None
    try:
        entry = json.loads(Path(path).read_text()).get(hashlib.sha256(token.encode()).hexdigest())
        if not isinstance(entry, dict) or entry.get('purpose') != 'crew-actor':
            return None
        if entry.get('revoked') is True or (entry.get('expiresAt') is not None and entry['expiresAt'] <= time.time()):
            return None
        value = {key: entry[key] for key in ('agentId', 'nativeSessionId', 'grant')}
        if not all(isinstance(v, str) and v for v in value.values()):
            return None
        return value
    except (OSError, ValueError, TypeError, KeyError):
        return None


class ActorCommunication:
    def __init__(self, db, policy=POLICY):
        self.db, self.policy = db, Path(policy)
        db.executescript('''
          CREATE TABLE IF NOT EXISTS crew_reply_allowance(
            recipient_session TEXT PRIMARY KEY, coordinator_session TEXT NOT NULL,
            available INTEGER NOT NULL CHECK(available IN (0,1)));
          CREATE TABLE IF NOT EXISTS crew_direction_attempts(
            id TEXT PRIMARY KEY, sender_session TEXT NOT NULL,
            recipient TEXT NOT NULL, recipient_session TEXT NOT NULL,
            allowed INTEGER NOT NULL, reason TEXT NOT NULL, observed REAL NOT NULL);
        ''')

    def settings(self):
        try:
            value = json.loads(self.policy.read_text())
            if value.get('schema') != 'vmfactory.crew-communication-policy/2':
                raise ValueError('Unknown policy schema')
            for key in ('directionAgentId', 'directionNativeSessionId', 'applicationTeamId'):
                if not isinstance(value.get(key), str) or not value[key]:
                    raise ValueError('Incomplete communication policy')
            return value
        except (OSError, ValueError, AttributeError) as error:
            raise CommunicationDenied('Crew communication policy is unavailable') from error

    @staticmethod
    def members(roster):
        rows = roster.get('crew', []) if isinstance(roster, dict) else []
        if not isinstance(rows, list):
            raise CommunicationDenied('Canonical crew membership is unavailable')
        result = {}
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get('id'), str):
                raise CommunicationDenied('Canonical crew membership is invalid')
            if row['id'] in result:
                raise CommunicationDenied('Canonical crew identities are ambiguous')
            if row.get('lifecycle', 'active') == 'active':
                result[row['id']] = row
        return result

    def principal(self, credential, roster, agents):
        if not isinstance(credential, dict):
            raise CommunicationDenied('An authenticated actor credential is required')
        settings = self.settings()
        member = self.members(roster).get(credential.get('agentId'))
        session = credential.get('nativeSessionId')
        if not member or member.get('sessionId') != session:
            raise CommunicationDenied('Actor is not bound to the current canonical crew session')
        if agents.get(member['id'], {}).get('nativeSessionId') != session:
            raise CommunicationDenied('Actor publisher has not confirmed the current native session')
        coordinator = roster.get('coordinatorSessionId')
        if credential.get('grant') == 'coordinator':
            if session != coordinator:
                raise CommunicationDenied('Credential does not identify the current coordinator')
        elif credential.get('grant') == 'application-directions':
            if (member['id'] != settings['directionAgentId'] or session != settings['directionNativeSessionId']):
                raise CommunicationDenied('Credential does not identify the authorized direction sender')
        elif credential.get('grant') != 'coordinator-reply':
            raise CommunicationDenied('Unknown actor grant')
        return credential

    def decision(self, credential, target, expected, roster, agents):
        principal = self.principal(credential, roster, agents)
        settings, members = self.settings(), self.members(roster)
        recipient = members.get(target)
        if not recipient or target == principal['agentId']:
            return False, 'Recipient is not another active canonical crew member'
        session = recipient.get('sessionId')
        if (not isinstance(expected, str) or expected != session or
                agents.get(target, {}).get('nativeSessionId') != expected):
            return False, 'The exact current recipient session must be confirmed'
        grant = principal['grant']
        if grant == 'coordinator':
            return True, 'Necessary coordinator handoff; one reply to the coordinator is permitted'
        if grant == 'application-directions':
            if session == roster.get('coordinatorSessionId'):
                return True, 'Necessary handoff to the current coordinator'
            if recipient.get('teamId') == settings['applicationTeamId']:
                return True, 'One-way application direction; no recipient reply allowance is created'
            return False, 'Directions are confined to current application-team members'
        # Explicitly deny replies to Ivo, regardless of any other allowance.
        if target == settings['directionAgentId']:
            return False, 'Team messages and replies to the application direction sender are forbidden'
        if session != roster.get('coordinatorSessionId'):
            return False, 'Routine crew-to-crew messages are forbidden'
        row = self.db.execute(
            'SELECT available FROM crew_reply_allowance WHERE recipient_session=? AND coordinator_session=?',
            (principal['nativeSessionId'], session)).fetchone()
        return (True, 'Single coordinator reply') if row and row[0] == 1 else (False, 'No outstanding coordinator reply allowance')

    def reserve(self, request_id, credential, target, expected, roster, agents):
        allowed, reason = self.decision(credential, target, expected, roster, agents)
        with self.db:
            if self.db.execute('SELECT 1 FROM crew_direction_attempts WHERE id=?', (request_id,)).fetchone():
                raise CommunicationDenied('This actor request was already attempted; do not replay it')
            self.db.execute('INSERT INTO crew_direction_attempts VALUES(?,?,?,?,?,?,?)',
                            (request_id, credential['nativeSessionId'], target, expected or '', int(allowed), reason, time.time()))
            if allowed and credential['grant'] == 'coordinator':
                self.db.execute('''INSERT INTO crew_reply_allowance VALUES(?,?,1)
                    ON CONFLICT(recipient_session) DO UPDATE SET coordinator_session=excluded.coordinator_session,available=1''',
                    (expected, credential['nativeSessionId']))
            elif allowed and credential['grant'] == 'coordinator-reply':
                changed = self.db.execute('''UPDATE crew_reply_allowance SET available=0
                    WHERE recipient_session=? AND coordinator_session=? AND available=1''',
                    (credential['nativeSessionId'], expected)).rowcount
                if changed != 1:
                    raise CommunicationDenied('The coordinator reply allowance was already consumed')
        if not allowed:
            raise CommunicationDenied(reason)
        return reason

    def context(self, credential, roster, agents):
        self.principal(credential, roster, agents)
        recipients = []
        for target, row in self.members(roster).items():
            session = row.get('sessionId')
            allowed, reason = self.decision(credential, target, session, roster, agents)
            if allowed:
                recipients.append({'agentId': target, 'nativeSessionId': session,
                                   'name': row.get('name', target), 'reason': reason})
        return {'schema': 'vmfactory.crew-actor-context/1', 'actor': credential,
                'recipients': recipients, 'repliesToDirectionSender': False,
                'roster': {'coordinatorSessionId': roster.get('coordinatorSessionId'),
                           'crew': [{key: row[key] for key in ('id','name','sessionId','lifecycle','teamId') if key in row}
                                    for row in self.members(roster).values()]}}
