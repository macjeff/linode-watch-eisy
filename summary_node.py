"""All the servers together."""

import time

import udi_interface

# values that are words added while the plugin runs
WORDS = ('GV4', 'GV5')


class SummaryNode(udi_interface.Node):
    id = 'servers'
    drivers = [
        {'driver': 'ST', 'value': 3, 'uom': 25, 'name': 'Servers'},
        {'driver': 'GV1', 'value': 0, 'uom': 56},
        {'driver': 'GV2', 'value': 0, 'uom': 56},
        {'driver': 'GV3', 'value': 0, 'uom': 56},
        {'driver': 'GV4', 'value': 0, 'uom': 25},
        {'driver': 'GV5', 'value': 0, 'uom': 25},
    ]

    def __init__(self, polyglot, primary, address, name, mgr):
        super().__init__(polyglot, primary, address, name)
        self.mgr = mgr
        self.words = {}

    def setDriver(self, driver, value, report=True, force=False, uom=None, text=None):
        if driver in WORDS:
            text = text or self.words.get(driver) or 'None Yet'
            self.words[driver] = text
            uom = 25
        return super().setDriver(driver, value, report=report, force=force, uom=uom, text=text)

    def reportDrivers(self):
        # one at a time with their words; one big batch can land on top of newer values
        for item in list(self.drivers):
            if any(item['driver'] == known['driver'] for known in SummaryNode.drivers):
                if item['driver'] not in WORDS or item['driver'] in self.words:
                    self.setDriver(item['driver'], item['value'], force=True)
        time.sleep(2)

    def check_now(self, command=None):
        import linode_core
        linode_core.check(self.mgr)

    commands = {'CHECK': check_now}
