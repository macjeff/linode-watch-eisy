"""Backups, snapshots and server details. Plain functions only."""

import datetime
import json
import os
import threading
import time

import udi_interface

import linode_core

LOGGER = udi_interface.LOGGER

NONE_YET, IN_PROGRESS, FINISHED, FAILED = range(4)
B_NONE, B_DONE, B_RUNNING, B_OLD, B_FAILED = range(5)
STARTED, DONE, BROKE = "DON", "DOF", "DFOF"
STATES = {"pending": IN_PROGRESS, "running": IN_PROGRESS, "paused": IN_PROGRESS,
          "needsPostProcessing": IN_PROGRESS, "successful": FINISHED,
          "failed": FAILED, "userAborted": FAILED}
DAY = 26 * 3600
MAX_WORDS = 300
# seconds for a value to arrive before the command that uses it, and between events
SETTLE = 3
LOCK = threading.Lock()


def when(text):
    """Seconds since 1970 for a Linode date (UTC), or 0."""
    try:
        value = datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return 0
    if value.tzinfo is None:
        value = value.replace(tzinfo=datetime.timezone.utc)
    return int(value.timestamp())


def words_for(seconds):
    """'Dec 12 6:06 PM' in local time, with a colon the screen can show."""
    if not seconds:
        return "None Yet"
    local = datetime.datetime.fromtimestamp(seconds)
    return "%s %d %d∶%02d %s" % (local.strftime("%b"), local.day, local.hour % 12 or 12,
                                   local.minute, "PM" if local.hour >= 12 else "AM")


def newest(reply):
    """The most recently made snapshot in a backups reply, or None."""
    block = (reply or {}).get("snapshot") or {}
    found = [s for s in (block.get("in_progress"), block.get("current"))
             if s and s.get("id") and s.get("status") in STATES]
    return max(found, key=lambda s: when(s.get("created"))) if found else None


def nightly(reply, now):
    """(state, finished time of the newest good automatic backup)."""
    items = [b for b in (reply or {}).get("automatic") or [] if b and b.get("status") in STATES]
    good = [when(b.get("finished")) for b in items if b.get("status") == "successful"]
    last = max(good) if good else 0
    if not items:
        return B_NONE, 0
    top = STATES[max(items, key=lambda b: when(b.get("created")))["status"]]
    if top == IN_PROGRESS:
        return B_RUNNING, last
    if top == FAILED:
        return B_FAILED, last
    return (B_DONE if now - last <= DAY else B_OLD), last


def step(old, snap):
    """(record to keep, commands to send) from the last record and the newest snapshot."""
    if snap is None:
        record = old or {"id": 0, "state": NONE_YET, "created": 0, "finished": 0}
        if record["state"] == IN_PROGRESS:
            return dict(record, state=FAILED), [BROKE]
        return record, []
    record = {"id": snap["id"], "state": STATES[snap["status"]],
              "created": when(snap.get("created")),
              "finished": when(snap.get("finished")) if snap["status"] == "successful" else 0}
    # the newer one vanished and an older one is showing again
    if old and record["id"] != old["id"] and record["created"] < old["created"]:
        if old["state"] == IN_PROGRESS:
            return dict(old, state=FAILED), [BROKE]
        return old, []
    if old is None:
        # first look: only a snapshot under way is news
        return record, [STARTED] if record["state"] == IN_PROGRESS else []
    if record["id"] == old["id"] and record["state"] == old["state"]:
        return record, []
    if record["state"] == IN_PROGRESS:
        return record, [STARTED]
    missed = record["id"] != old["id"]
    end = DONE if record["state"] == FINISHED else BROKE
    return record, [STARTED, end] if missed else [end]


def stop_words(record):
    if record["state"] == IN_PROGRESS:
        return "In Progress"
    if record["state"] == FAILED:
        return "Failed"
    return words_for(record["finished"])


def event_time(command, record, now):
    key = {STARTED: "created", DONE: "finished"}.get(command)
    return words_for((record.get(key) if key else 0) or now)


def system_name(image):
    """'linode/ubuntu20.04' -> 'Ubuntu 20.04'."""
    text = str(image or "").split("/")[-1]
    if not text:
        return "None Yet"
    name = text.rstrip("0123456789.")
    return ("%s %s" % (name.replace("-", " ").title().strip(), text[len(name):])).strip()


def details(mgr, ident, server, places):
    """(numbers, words) about one server, only what Linode actually sent."""
    numbers, texts = [], []
    if server:
        spec = server.get("specs") or {}
        backups = server.get("backups") or {}
        if "enabled" in backups:
            numbers.append(("GV13", 1 if backups["enabled"] else 0))
        if "watchdog_enabled" in server:
            numbers.append(("GV14", 1 if server["watchdog_enabled"] else 0))
        if spec.get("memory"):
            numbers.append(("GV18", round(spec["memory"] / 1024.0, 2)))
        if spec.get("vcpus"):
            numbers.append(("GV19", spec["vcpus"]))
        if spec.get("disk"):
            numbers.append(("GV20", round(spec["disk"] / 1024.0, 2)))
        region = server.get("region")
        texts.append(("GV21", places.get(region) or region or "None Yet"))
        texts.append(("GV22", system_name(server.get("image"))))
        texts.append(("GV23", linode_core.public_address(server) or "None Yet"))
    try:
        month = linode_core.api(mgr, "/linode/instances/%s/transfer" % ident)
        quota = float(month.get("quota") or 0)
        if quota:
            numbers.append(("GV15", round(float(month.get("used") or 0) / (quota * 1e9) * 100, 1)))
        numbers.append(("GV16", month.get("billable") or 0))
    except Exception as ex:
        LOGGER.info("No transfer figures for %s: %s" % (ident, ex))
    return numbers, texts


def lookups(mgr):
    """The server list by id, and the names of Linode's locations."""
    servers, places = {}, getattr(mgr, "places", None)
    try:
        servers = {str(s["id"]): s for s in linode_core.list_servers(mgr)}
    except Exception as ex:
        LOGGER.info("No server details: %s" % ex)
    if not places:
        try:
            data = linode_core.api(mgr, "/regions").get("data") or []
            places = mgr.places = {r["id"]: r.get("label") for r in data}
        except Exception as ex:
            LOGGER.info("No location names: %s" % ex)
    return servers, places or {}


def index_for(words, text):
    """(index, added) for text; the oldest slot is used again when full."""
    if text == "None Yet":
        return 0, False
    for key, value in words["names"].items():
        if value == text:
            return int(key), False
    index = words["next"] if words["next"] <= MAX_WORDS else 1
    words["names"][str(index)] = text
    words["next"] = index + 1
    return index, True


def push_profile(mgr, words):
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "profile.json")
    with open(base, "r", encoding="utf-8") as f:
        profile = json.load(f)
    names = words["names"]
    top = max(int(k) for k in names)
    for editor in profile["editors"]:
        if editor["id"] == "lw_time":
            editor["ranges"][0]["names"] = names
            editor["ranges"][0]["subset"] = "0-%d" % top if top else "0"
    mgr.poly.updateJsonProfile(profile, {"waitResponse": True})


def set_word(node, words, driver, text):
    index, added = index_for(words, text)
    node.setDriver(driver, index, report=True, uom=25, text=text)
    return added


def tick(mgr):
    if mgr.started and linode_core.token(mgr):
        threading.Thread(target=run, args=(mgr,), daemon=True).start()


def run(mgr):
    if not LOCK.acquire(blocking=False):
        return
    try:
        folder = os.path.dirname(mgr.path)
        path = os.path.join(folder, "snapshots.json")
        word_path = os.path.join(folder, "words.json")
        records = linode_core.load_json(path, {})
        words = linode_core.load_json(word_path, {"names": {"0": "None Yet"}, "next": 1})
        now = time.time()
        changed, added, shown, backed_up, asked, news = False, False, [], 0, 0, []
        servers, places = lookups(mgr)
        for ident, node in list(mgr.nodes.items()):
            try:
                reply = linode_core.api(mgr, "/linode/instances/%s/backups" % ident)
            except Exception as ex:
                LOGGER.info("No backup figures for %s: %s" % (ident, ex))
                continue
            asked += 1
            record, send = step(records.get(ident), newest(reply))
            state, last = nightly(reply, now)
            backed_up += 1 if last and now - last <= DAY else 0
            numbers, more = details(mgr, ident, servers.get(ident), places)
            texts = [("GV9", words_for(last)), ("GV10", words_for(record["created"])),
                     ("GV11", stop_words(record))] + more
            values = []
            for driver, text in texts:
                index, new = index_for(words, text)
                added = added or new
                values.append((driver, index, text))
            name = (servers.get(ident) or {}).get("label") or getattr(node, "name", ident)
            for command in send:
                item = (command, name, event_time(command, record, now))
                for text in item[1:]:
                    added = index_for(words, text)[1] or added
                news.append(item)
            if record["finished"]:
                numbers.append(("GV8", max(int((now - record["finished"]) // 3600), 0)))
            numbers = [("GV7", record["state"]), ("GV12", state)] + numbers
            shown.append((ident, node, numbers, values, send))
            if records.get(ident) != record:
                records[ident] = record
                changed = True
        if added or not getattr(mgr, "words_pushed", False):
            push_profile(mgr, words)
            mgr.words_pushed = True
            linode_core.save_json(word_path, words)
        for ident, node, numbers, values, send in shown:
            for driver, value in numbers:
                node.setDriver(driver, value, report=True)
            # only changes are reported, so an unchanged value costs nothing
            for driver, index, text in values:
                node.setDriver(driver, index, report=True, uom=25, text=text)
            for command in send:
                LOGGER.warning("Snapshot %s for server %s" % (command, ident))
                node.reportCmd(command)
        if asked and mgr.summary is not None:
            mgr.summary.setDriver("GV3", backed_up, report=True)
        if mgr.summary is not None:
            # one event at a time, so each message names the right server
            for command, name, at in news:
                set_word(mgr.summary, words, "GV4", name)
                set_word(mgr.summary, words, "GV5", at)
                time.sleep(SETTLE)
                mgr.summary.reportCmd(command)
                time.sleep(SETTLE)
            last_news = list(news[-1][1:]) if news else words.get("last")
            if last_news:
                set_word(mgr.summary, words, "GV4", last_news[0])
                set_word(mgr.summary, words, "GV5", last_news[1])
                if news:
                    words["last"] = last_news
                    linode_core.save_json(word_path, words)
        if changed:
            linode_core.save_json(path, records)
    except Exception as ex:
        LOGGER.error("Backup check failed: %r" % ex)
    finally:
        LOCK.release()
