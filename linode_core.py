"""Work for the Linode Watch plugin. Plain functions only."""

import json
import os
import socket
import threading
import time
import types

import udi_interface

LOGGER = udi_interface.LOGGER

API = "https://api.linode.com/v4"
AGENT = "eisy-linode-watch/1.0"
STATES = {"running": 0, "offline": 1, "booting": 2, "rebooting": 3, "shutting_down": 4,
          "busy": 5, "provisioning": 6, "migrating": 7, "stopped": 9, "billing_suspension": 10}
RUNNING, OFFLINE, CHANGED, CANNOT, NOT_FOUND = 0, 1, 8, 11, 12
ALL_OK, PROBLEM, CANNOT_CHECK, NO_KEY = range(4)
NOT_CHECKED, YES, NO = range(3)
RESTART_GAP = 600


def refused(status):
    return PermissionError("Linode refused the token (%d)" % status)


def api(mgr, path, method="GET"):
    import requests
    headers = {"Authorization": "Bearer " + token(mgr), "User-Agent": AGENT}
    reply = requests.request(method, API + path, headers=headers, timeout=20)
    if reply.status_code in (401, 403):
        raise refused(reply.status_code)
    reply.raise_for_status()
    return reply.json() if reply.content else {}


def list_servers(mgr):
    found, page = [], 1
    while True:
        reply = api(mgr, "/linode/instances?page=%d&page_size=500" % page)
        found += reply.get("data") or []
        if page >= int(reply.get("pages") or 1):
            return found
        page += 1


def token(mgr):
    return str(mgr.params.get("api_token") or "").strip()


def number(mgr, key, default, low, high):
    try:
        value = int(float(str(mgr.params.get(key, default)).strip() or default))
    except (TypeError, ValueError):
        value = default
    return min(max(value, low), high)


def may_restart(mgr):
    return str(mgr.params.get("allow_restart") or "").strip().lower() in ("yes", "y", "true")


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            value = json.load(f)
        return value if isinstance(value, dict) else default
    except (OSError, ValueError):
        return default


def save_json(path, value):
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(value, f)
        os.replace(tmp, path)
    except OSError as ex:
        LOGGER.error("Could not save %s: %s" % (path, ex))


def begin(controller, persist_dir, params):
    path = os.path.join(persist_dir, "servers.json")
    return types.SimpleNamespace(
        ctl=controller, poly=controller.poly, path=path,
        refresh=os.path.join(persist_dir, "dev_node_refresh.json"),
        params=dict(params or {}), known=load_json(path, {}), nodes={}, summary=None,
        info={}, misses={}, answers={}, restarted={}, fails=0, checked=0.0, started=False,
        lock=threading.Lock())


def address_of(ident):
    return "s%s" % str(ident)[-13:]


def node_refresh(mgr):
    """Developer switch to reload the nodes: 0 removes them, the next start adds them."""
    state = load_json(mgr.refresh, {}).get("node_refresh")
    if state == 1:
        return False
    if state == 0:
        for address in ["summary"] + [address_of(i) for i in mgr.known]:
            mgr.poly.delNode(address)
    save_json(mgr.refresh, {"node_refresh": 2 if state == 0 else 1})
    try:
        os.chmod(mgr.refresh, 0o666)
    except OSError:
        pass
    return state == 0


def add_server(mgr, ident, label):
    """The node for a server; True as second value when it was just added."""
    if ident in mgr.nodes:
        return mgr.nodes[ident], False
    from server_node import ServerNode
    name = mgr.poly.getValidName(label) or "Server %s" % ident
    node = ServerNode(mgr.poly, mgr.ctl.address, address_of(ident), name, mgr, ident)
    mgr.poly.addNode(node)
    mgr.nodes[ident] = node
    return node, True


def start(mgr):
    threading.Thread(target=first_run, args=(mgr,), daemon=True).start()


def first_run(mgr):
    from summary_node import SummaryNode
    if node_refresh(mgr):
        return
    mgr.summary = SummaryNode(mgr.poly, mgr.ctl.address, "summary", "Linode Servers", mgr)
    mgr.poly.addNode(mgr.summary)
    for ident, label in mgr.known.items():
        add_server(mgr, ident, label)
    # let the nodes settle before the first values are sent
    time.sleep(5)
    mgr.started = True
    run(mgr)


def params(mgr, values):
    changed = dict(values) != mgr.params
    mgr.params = dict(values)
    if mgr.started and changed:
        mgr.fails = 0
        check(mgr)


def tick(mgr):
    if mgr.started and time.time() - mgr.checked >= number(mgr, "check_minutes", 5, 1, 60) * 60 - 30:
        check(mgr)


def check(mgr):
    if mgr.summary is None:
        return
    threading.Thread(target=run, args=(mgr,), daemon=True).start()


def put(node, driver, value):
    node.setDriver(driver, value, report=True)


def all_cannot(mgr, summary):
    put(mgr.summary, "ST", summary)
    for node in mgr.nodes.values():
        put(node, "ST", CANNOT)
        put(node, "GV1", NOT_CHECKED)


def notice(mgr, key, text):
    if text:
        mgr.poly.Notices[key] = text
    elif key in mgr.poly.Notices:
        mgr.poly.Notices.delete(key)


def public_address(server):
    for ip in server.get("ipv4") or []:
        if not str(ip).startswith("192.168."):
            return str(ip)
    return ""


def connects(host, port):
    try:
        with socket.create_connection((host, port), timeout=5):
            return True
    except OSError:
        return False


def answering(mgr, ident, host, port):
    """Yes at once. No after two misses in a row, but only for a server that has answered
    before: one that never has is most likely behind a firewall."""
    path = os.path.join(os.path.dirname(mgr.path), "answered.json")
    if not port or not host:
        mgr.misses.pop(ident, None)
        mgr.answers[ident] = NOT_CHECKED
    elif connects(host, port):
        mgr.misses[ident] = 0
        mgr.answers[ident] = YES
        answered = load_json(path, {})
        if answered.get(ident) != port:
            answered[ident] = port
            save_json(path, answered)
    else:
        mgr.misses[ident] = mgr.misses.get(ident, 0) + 1
        if mgr.misses[ident] >= 2:
            mgr.answers[ident] = NO if load_json(path, {}).get(ident) == port else NOT_CHECKED
    return mgr.answers.get(ident, NOT_CHECKED)


def latest(series):
    """The newest value in a list of [time, value] pairs (either order)."""
    if not series:
        return None
    values = [v for v in series[-1] if isinstance(v, (int, float)) and v < 1e11]
    return values[0] if values else None


def usage(mgr, ident, node):
    try:
        data = api(mgr, "/linode/instances/%s/stats" % ident).get("data") or {}
        net = data.get("netv4") or {}
        cpu = latest(data.get("cpu"))
        if cpu is not None:
            put(node, "GV2", round(cpu, 1))
        for driver, key in (("GV3", "in"), ("GV4", "out")):
            bits = latest(net.get(key))
            if bits is not None:
                put(node, driver, round(bits / 1000000.0, 2))
    except Exception as ex:
        LOGGER.info("No statistics for %s: %s" % (ident, ex))
    try:
        month = api(mgr, "/linode/instances/%s/transfer" % ident)
        put(node, "GV5", round(float(month.get("used") or 0) / 1e9, 2))
        put(node, "GV6", month.get("quota") or 0)
    except Exception as ex:
        LOGGER.info("No transfer figures for %s: %s" % (ident, ex))


def run(mgr):
    if not mgr.lock.acquire(blocking=False):
        return
    try:
        mgr.checked = time.time()
        if not token(mgr):
            notice(mgr, "setup", "Open Configuration, follow the steps there to make a Linode "
                                 "token, put it in <b>api_token</b> and save.")
            all_cannot(mgr, NO_KEY)
            return
        notice(mgr, "setup", None)
        try:
            servers = list_servers(mgr)
        except PermissionError as ex:
            LOGGER.warning(str(ex))
            notice(mgr, "key", "Linode did not accept the token. Make a new one with "
                               "<b>Linodes: Read Only</b>, put it in <b>api_token</b> and save.")
            all_cannot(mgr, CANNOT_CHECK)
            return
        except Exception as ex:
            mgr.fails += 1
            LOGGER.warning("Could not ask Linode (%d in a row): %s" % (mgr.fails, ex))
            if mgr.fails >= 3:
                all_cannot(mgr, CANNOT_CHECK)
            return
        mgr.fails = 0
        notice(mgr, "key", None)
        show(mgr, servers)
    except Exception as ex:
        LOGGER.error("Server check failed: %r" % ex)
    finally:
        mgr.lock.release()


def show(mgr, servers):
    added = False
    for server in servers:
        ident = str(server["id"])
        mgr.known[ident] = str(server.get("label") or ident)
        added = add_server(mgr, ident, mgr.known[ident])[1] or added
    if added:
        time.sleep(5)
    save_json(mgr.path, mgr.known)
    port = number(mgr, "check_port", 443, 0, 65535)
    problems, seen = 0, set()
    for server in servers:
        ident = str(server["id"])
        seen.add(ident)
        node = mgr.nodes[ident]
        state = STATES.get(server.get("status"), CHANGED)
        mgr.info[ident] = state
        host = public_address(server) if state == RUNNING else ""
        answers = answering(mgr, ident, host, port)
        put(node, "ST", state)
        put(node, "GV1", answers)
        usage(mgr, ident, node)
        if state != RUNNING or answers == NO:
            problems += 1
    for ident, node in mgr.nodes.items():
        if ident not in seen:
            put(node, "ST", NOT_FOUND)
            put(node, "GV1", NOT_CHECKED)
    put(mgr.summary, "GV1", len(servers))
    put(mgr.summary, "GV2", problems)
    put(mgr.summary, "ST", PROBLEM if problems else ALL_OK)


def restart_later(mgr, ident):
    threading.Thread(target=restart, args=(mgr, ident), daemon=True).start()


def restart(mgr, ident):
    if not may_restart(mgr):
        notice(mgr, "restart", "Restart is off. To use it set <b>allow_restart</b> to yes and give "
                               "the token <b>Linodes: Read/Write</b>.")
        return False
    if time.time() - mgr.restarted.get(ident, 0) < RESTART_GAP:
        LOGGER.warning("Restart of %s ignored: one was sent in the last 10 minutes" % ident)
        return False
    action = "boot" if mgr.info.get(ident) == OFFLINE else "reboot"
    try:
        api(mgr, "/linode/instances/%s/%s" % (ident, action), "POST")
    except PermissionError:
        notice(mgr, "restart", "Linode refused the restart. The token needs <b>Linodes: "
                               "Read/Write</b>.")
        return False
    except Exception as ex:
        LOGGER.error("Restart of %s failed: %s" % (ident, ex))
        notice(mgr, "restart", "The restart did not go through. Check the server at Linode.")
        return False
    mgr.restarted[ident] = time.time()
    notice(mgr, "restart", None)
    LOGGER.warning("Sent %s to server %s" % (action, ident))
    time.sleep(20)
    run(mgr)
    return True
