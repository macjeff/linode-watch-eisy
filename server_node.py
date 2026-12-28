"""One Linode server."""

import time

import udi_interface

# values that are words added while the plugin runs
WORDS = ('GV9', 'GV10', 'GV11', 'GV21', 'GV22', 'GV23')


class ServerNode(udi_interface.Node):
    id = 'server'
    drivers = [
        {'driver': 'ST', 'value': 11, 'uom': 25, 'name': 'Server'},
        {'driver': 'GV1', 'value': 0, 'uom': 25},
        {'driver': 'GV12', 'value': 0, 'uom': 25},
        {'driver': 'GV9', 'value': 0, 'uom': 25},
        {'driver': 'GV13', 'value': 0, 'uom': 25},
        {'driver': 'GV7', 'value': 0, 'uom': 25},
        {'driver': 'GV10', 'value': 0, 'uom': 25},
        {'driver': 'GV11', 'value': 0, 'uom': 25},
        {'driver': 'GV8', 'value': 0, 'uom': 20},
        {'driver': 'GV2', 'value': 0, 'uom': 51},
        {'driver': 'GV3', 'value': 0, 'uom': 56},
        {'driver': 'GV4', 'value': 0, 'uom': 56},
        {'driver': 'GV5', 'value': 0, 'uom': 56},
        {'driver': 'GV6', 'value': 0, 'uom': 56},
        {'driver': 'GV15', 'value': 0, 'uom': 51},
        {'driver': 'GV16', 'value': 0, 'uom': 56},
        {'driver': 'GV14', 'value': 0, 'uom': 25},
        {'driver': 'GV21', 'value': 0, 'uom': 25},
        {'driver': 'GV22', 'value': 0, 'uom': 25},
        {'driver': 'GV23', 'value': 0, 'uom': 25},
        {'driver': 'GV18', 'value': 0, 'uom': 56},
        {'driver': 'GV19', 'value': 0, 'uom': 56},
        {'driver': 'GV20', 'value': 0, 'uom': 56},
    ]

    def __init__(self, polyglot, primary, address, name, mgr, ident):
        super().__init__(polyglot, primary, address, name)
        self.mgr = mgr
        self.ident = ident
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
            if any(item['driver'] == known['driver'] for known in ServerNode.drivers):
                if item['driver'] not in WORDS or item['driver'] in self.words:
                    self.setDriver(item['driver'], item['value'], force=True)
        time.sleep(2)

    def restart(self, command=None):
        import linode_core
        linode_core.restart_later(self.mgr, self.ident)

    commands = {'RESTART': restart}
