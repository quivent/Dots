"""Connect signed communication commands to Crew's native Operations guard."""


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
        operations.apply_change(
            policy, directory['bindings'], directory['locations'], directory['accounts'],
            qualified_servers, qualified_accounts, body,
        )

    return read_directory, apply_communication
