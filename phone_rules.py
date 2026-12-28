"""Which node values send a phone alert."""
TITLE = 'Linode Watch'
# (nodedef, driver, label, bad values or 'count', words, good values)
RULES = [('server', 'ST', 'server', {1, 10, 12, 9}, {0: 'Running', 1: 'Offline', 9: 'Stopped', 10: 'Suspended For Billing', 12: 'Not Found'}, {0}), ('server', 'GV12', 'nightly backup', {3, 4}, {1: 'Done', 3: 'Not In Last Day', 4: 'Failed'}, {1}), ('server', 'GV7', 'snapshot', {1, 3}, {1: 'Started', 2: 'Finished', 3: 'Failed'}, {2}), ('server', 'GV1', 'answering', {2}, {1: 'Yes', 2: 'No'}, {1}), ('server', 'GV13', 'backups', {0}, {0: 'Turned Off', 1: 'On'}, {1})]
PHRASE = {'snapshot': {1: 'snapshot started', 2: 'snapshot finished', 3: 'snapshot failed'}, 'answering': {'any': 'server not answering'}, 'backups': {'any': 'backups turned off'}}
BACKUP = {0: 'None Yet', 1: 'Done', 2: 'In Progress', 3: 'Not In Last Day', 4: 'Failed'}


def report(nodes, text, number):
    """The daily report: each server's nightly backup and when the last good one finished."""
    parts = []
    for n in nodes:
        if n.id != 'server':
            continue
        state = BACKUP.get(number(n, 'GV12'), 'None Yet')
        last = str(text(n, 'GV9') or 'None Yet').replace('\u2236', ':')
        parts.append('%s: backup %s, last good one %s' % (n.name, state, last))
    return 'Nightly backups. ' + '. '.join(parts) if parts else ''

