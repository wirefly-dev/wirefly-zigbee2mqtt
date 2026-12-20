"""A fake MQTT broker (3.1.1, QoS 0 and 1) that also plays Zigbee2MQTT: a lamp, a plug, a sensor and a button.

A message on `zigbee2mqtt/<device>/set` changes the device and publishes its new state on `zigbee2mqtt/<device>`,
as Zigbee2MQTT does. `zigbee2mqtt/bridge/devices` and the states are retained. The test flows run this same file
in a Function node (examples/tests), so it uses nothing but the standard library.
"""

import asyncio
import json

BASE = "zigbee2mqtt"
DEVICES = {
    "lamp": {"type": "Router", "model": "LED1545G12", "vendor": "IKEA", "description": "TRADFRI bulb",
             "features": ["state", "brightness", "color_temp"], "state": {"state": "OFF", "brightness": 254, "linkquality": 120}},
    "plug": {"type": "Router", "model": "TS011F", "vendor": "Tuya", "description": "Smart plug",
             "features": ["state", "power", "energy"], "state": {"state": "ON", "power": 12.5, "energy": 3.2}},
    "sensor": {"type": "EndDevice", "model": "WSDCGQ11LM", "vendor": "Aqara", "description": "Temperature sensor",
               "features": ["temperature", "humidity", "battery"], "state": {"temperature": 21.5, "humidity": 48, "battery": 90}},
    "button": {"type": "EndDevice", "model": "WXKG11LM", "vendor": "Aqara", "description": "Wireless button",
               "features": ["action", "battery"], "state": {"action": "", "battery": 80}},
}  # fmt: skip


def make_box():
    box = {"clients": {}, "retained": {}, "devices": json.loads(json.dumps(DEVICES)), "servers": [], "published": []}
    box["retained"][f"{BASE}/bridge/devices"] = json.dumps(
        [{"friendly_name": "Coordinator", "type": "Coordinator", "ieee_address": "0x00"}]
        + [
            {
                "friendly_name": name,
                "ieee_address": f"0x{i:016x}",
                "type": d["type"],
                "supported": True,
                "definition": {
                    "model": d["model"],
                    "vendor": d["vendor"],
                    "description": d["description"],
                    "exposes": [{"type": "numeric", "property": f, "name": f} for f in d["features"]],
                },
            }
            for i, (name, d) in enumerate(DEVICES.items(), 1)
        ]
    ).encode()
    for name, d in box["devices"].items():
        box["retained"][f"{BASE}/{name}"] = json.dumps(d["state"]).encode()
    return box


def matches(flt, topic):
    f, t = flt.split("/"), topic.split("/")
    for i, part in enumerate(f):
        if part == "#":
            return True
        if i >= len(t) or (part != "+" and part != t[i]):
            return False
    return len(f) == len(t)


def packet(kind, body):
    n, length = len(body), b""
    while True:
        byte, n = n % 128, n // 128
        length += bytes([byte | (128 if n else 0)])
        if not n:
            return bytes([kind]) + length + body


def publish_packet(topic, payload, retain=False):
    t = topic.encode()
    return packet(0x30 | (1 if retain else 0), len(t).to_bytes(2, "big") + t + payload)


def route(box, topic, payload):
    box["published"].append((topic, payload))
    for writer, filters in list(box["clients"].items()):
        if any(matches(f, topic) for f in filters):
            writer.write(publish_packet(topic, payload))
    # Zigbee2MQTT: an order to a device changes it, and the new state is published
    head, _, rest = topic.partition("/")
    name, _, cmd = rest.partition("/")
    if head == BASE and cmd == "set" and name in box["devices"]:
        try:
            order = json.loads(payload)
        except ValueError:
            return
        state = box["devices"][name]["state"]
        if isinstance(order, dict):
            for k, v in order.items():
                if k == "state" and str(v).upper() == "TOGGLE":
                    v = "OFF" if state.get("state") == "ON" else "ON"
                state[k] = v.upper() if k == "state" and isinstance(v, str) else v
        new = json.dumps(state).encode()
        box["retained"][f"{BASE}/{name}"] = new
        route(box, f"{BASE}/{name}", new)


def press(box, name, action):
    """A button pressed: its action, then an empty action, as Zigbee2MQTT publishes."""
    for a in (action, ""):
        box["devices"][name]["state"]["action"] = a
        route(box, f"{BASE}/{name}", json.dumps(box["devices"][name]["state"]).encode())


async def _client(box, reader, writer):
    box["clients"][writer] = set()
    try:
        while first := await reader.read(1):
            mult, length = 1, 0
            while True:
                b = (await reader.readexactly(1))[0]
                length += (b & 127) * mult
                mult *= 128
                if b < 128:
                    break
            body = await reader.readexactly(length) if length else b""
            kind, flags = first[0] >> 4, first[0] & 15
            if kind == 1:  # CONNECT
                writer.write(b"\x20\x02\x00\x00")
            elif kind == 3:  # PUBLISH
                n = int.from_bytes(body[:2], "big")
                topic, rest = body[2 : 2 + n].decode(), body[2 + n :]
                qos = (flags >> 1) & 3
                if qos:
                    writer.write(b"\x40\x02" + rest[:2])
                    rest = rest[2:]
                if flags & 1:
                    box["retained"][topic] = rest
                route(box, topic, rest)
            elif kind == 8:  # SUBSCRIBE
                pid, i, granted, new = body[:2], 2, b"", []
                while i < len(body):
                    n = int.from_bytes(body[i : i + 2], "big")
                    new.append(body[i + 2 : i + 2 + n].decode())
                    granted += b"\x00"
                    i += 3 + n
                writer.write(packet(0x90, pid + granted))
                box["clients"][writer].update(new)
                for topic, payload in box["retained"].items():
                    if any(matches(f, topic) for f in new):
                        writer.write(publish_packet(topic, payload, retain=True))
            elif kind == 10:  # UNSUBSCRIBE
                pid, i = body[:2], 2
                while i < len(body):
                    n = int.from_bytes(body[i : i + 2], "big")
                    box["clients"][writer].discard(body[i + 2 : i + 2 + n].decode())
                    i += 2 + n
                writer.write(b"\xb0\x02" + pid)
            elif kind == 12:  # PINGREQ
                writer.write(b"\xd0\x00")
            elif kind == 14:  # DISCONNECT
                break
            await writer.drain()
    except (asyncio.IncompleteReadError, ConnectionError):
        pass
    finally:
        box["clients"].pop(writer, None)
        writer.close()


async def serve(box, port=0):
    """Starts the broker on 127.0.0.1; returns its port."""
    server = await asyncio.start_server(lambda r, w: _client(box, r, w), "127.0.0.1", port)
    box["servers"].append(server)
    return server.sockets[0].getsockname()[1]


async def stop(box):
    for w in list(box["clients"]):
        w.close()
    for s in box["servers"]:
        s.close()
        if hasattr(s, "abort_clients"):  # Python 3.13: wait_closed() waits for every connection to end
            s.abort_clients()
        await asyncio.wait_for(s.wait_closed(), 2)
