"""Connect signed communication commands to Crew's native Operations guard."""

from crew_grant_command import GrantCommandError


def operations_adapter(operations, qualified_servers, qualified_accounts):
    def read_directory(db):
        policy, roster, db_revision, bindings = operations.read_authority(db)
        locations = operations.crew_member_servers(roster['crew'], roster.get('servers', []))
        accounts = operations.crew_member_accounts(roster['crew'])
        directory = operations.snapshot(
            policy, roster, db_revision, bindings, locations, accounts,
            qualified_servers, qualified_accounts,
        )
        return dict(directory, databaseRevision=db_revision, bindings=bindings,
                    locations=locations, accounts=accounts)

    def apply_communication(policy, grant, directory):
        recipient = grant['recipientSessionId']
        body = {
            'action': 'appointCoordinator',
            'memberId': grant['memberId'],
            'sessionId': grant['sessionId'],
            'expectedRevision': grant['revision'],
            'scope': 'Owner-authorized Crew communication',
            'recipientSessions': [recipient],
        }
        operations.require_change(body)
        member = grant['memberId']
        managed = policy.setdefault(operations.GRANTS, {})
        existing = managed.get(member)
        validation_policy = policy
        if existing is not None:
            if (existing.get('grantOrigin') != 'signed-owner-command'
                    or operations.operations_grant(policy, member, grant['sessionId']) is None
                    or operations.operations_grant_status(existing)
                    or not operations.operations_placement_matches(
                        existing, grant['sessionId'], directory['locations'], directory['accounts'],
                    )):
                raise GrantCommandError('The existing communication policy cannot be extended by this command.')
            body['recipientSessions'] = list(dict.fromkeys([*existing['recipients'], recipient]))
            validation_policy = dict(policy, **{
                operations.GRANTS: {key: value for key, value in managed.items() if key != member},
            })
        validated = operations.apply_change(
            validation_policy, directory['bindings'], directory['locations'], directory['accounts'],
            qualified_servers, qualified_accounts, body,
        )
        if existing is None:
            validated['grantOrigin'] = 'signed-owner-command'
        else:
            existing['recipients'] = validated['recipients']

    return read_directory, apply_communication
