"""Zigbee2MQTT: the Zigbee devices of a Zigbee2MQTT bridge as nodes, over Wirefly's MQTT broker connection."""

from __future__ import annotations

import json
import math
from typing import Any, ClassVar

from pydantic import field_validator
from wirefly.node import Field, Msg, Node, SendFn

NO_BROKER = "connect an MQTT broker"
SHOWN = ("state", "temperature", "humidity", "power", "contact", "occupancy", "action", "battery")


def _name(v: str, what: str) -> str:
    v = v.strip().strip("/")
    if not v or any(c in v for c in "+#\0"):
        raise ValueError(f"{what}: a name without + or #")
    return v


def _properties(items: Any, out: list[str]) -> None:
    """The properties of Zigbee2MQTT's `exposes`, nested features included, in order and once each."""
    for e in items if isinstance(items, list) else []:
        if isinstance(e, dict):
            if e.get("property") and e["property"] not in out:
                out.append(e["property"])
            _properties(e.get("features"), out)


class _Z2M(Node):
    """Shared: the broker connection of the node wired to the broker port (as MQTT in and out use it)."""

    uses = {"broker": "mqtt"}  # noqa: RUF012 - class-level declaration, never mutated
    category = "home"
    color = "#ffc135"

    def _attach(self) -> Any:
        conn = getattr(self.server("broker"), "connection", None)
        if conn is None:
            self.status("red", NO_BROKER)
            return None
        self._conn = conn
        conn.status_listeners.add(self._on_conn)
        self._on_conn(conn.connected, "connected" if conn.connected else "connecting…")
        return conn

    def _on_conn(self, connected: bool, text: str) -> None:
        # once connected, the retained state follows at once and replaces this status
        self.status("green" if connected else ("yellow" if "connecting" in text else "red"), text)

    def _decode(self, m: Any) -> Any:
        raw = m.payload if isinstance(m.payload, bytes) else str(m.payload).encode()
        try:
            return json.loads(raw)
        except ValueError:
            return raw.decode(errors="replace")

    async def on_stop(self) -> None:
        conn = getattr(self, "_conn", None)
        if conn is not None:
            conn.status_listeners.discard(self._on_conn)
            await conn.unsubscribe(self._on_mqtt)
            self._conn = None

    def _on_mqtt(self, m: Any) -> None:
        raise NotImplementedError


class Z2mDevice(_Z2M):
    """A Zigbee device of Zigbee2MQTT: its state comes out, orders go in (a lamp, a plug, a sensor, a button).

    Wire its **broker** port (at the top) to the MQTT broker node of the broker Zigbee2MQTT publishes to.

    ### Inputs
    - `"on"`, `"off"`, `"toggle"`, `true` or `false` — switches the device (`{"state": "ON"}`…).
    - an object — sent as it is to `zigbee2mqtt/<device>/set`: `{"brightness": 120}`,
      `{"state": "ON", "color_temp": 350}`. Zigbee2MQTT's page of the device lists what it takes.

    ### Outputs
    - **Output** — the device's state, each time Zigbee2MQTT publishes it: `payload` the whole state
      (`{"state": "ON", "brightness": 254, "linkquality": 120}`), or only **Property** when it is set;
      `topic` the device's name.

    ### Configuration
    - **Device** — its friendly name in Zigbee2MQTT, such as `living room lamp`. The **Zigbee2MQTT devices**
      node lists them.
    - **Property** — only this property of the state, such as `temperature`, `occupancy` or `action` (a
      button's press); empty: the whole state.
    - **Changes only** — with a **Property**, only when its value changes (on by default); a button's `action`
      comes at every press, and its empty value after a press never comes.
    - **Base topic** — Zigbee2MQTT's base topic, `zigbee2mqtt` by default.

    ### Details
    - The status shows the main values: `ON · 254`, `21.5 °C · 48 %`, `single`.
    - At deploy, the last state the broker kept (Zigbee2MQTT retains it when asked to) comes out at once.
    """

    type = "z2m-device"
    label = "Zigbee device"
    icon = "lightbulb"
    inputs = 1
    outputs = 1
    output_labels: ClassVar[list[str]] = ["state"]

    class Config(Node.Config):
        device: str = Field(default="lamp", title="Device", check="required", max_length=200)
        prop: str = Field(
            default="", title="Property", hint="temperature, action…; empty: the whole state", max_length=100
        )
        changes_only: bool = Field(default=True, title="Changes only")
        base: str = Field(default="zigbee2mqtt", title="Base topic", max_length=200)

        @field_validator("device")
        @classmethod
        def _device(cls, v: str) -> str:
            return _name(v, "device")

        @field_validator("base")
        @classmethod
        def _base(cls, v: str) -> str:
            return _name(v, "base topic")

    async def on_start(self) -> None:
        self._last: Any = object()
        c = self.config
        self._topic = f"{c.base}/{c.device}"
        conn = self._attach()
        if conn is not None:
            await conn.subscribe(self._topic, 0, self._on_mqtt)

    def _on_mqtt(self, m: Any) -> None:
        state = self._decode(m)
        if not isinstance(state, dict):
            return
        self._show(state)
        prop = self.config.prop
        if not prop:
            self.create_task(self.send(self.new_message(state, topic=self.config.device)))
            return
        if prop not in state:
            return
        value = state[prop]
        if prop == "action" and value in ("", None):
            return  # the empty action Zigbee2MQTT sends after a press
        if self.config.changes_only and prop != "action" and value == self._last:
            return
        self._last = value
        self.create_task(self.send(self.new_message(value, topic=self.config.device)))

    def _show(self, st: dict[str, Any]) -> None:
        parts = []
        for k in SHOWN:
            v = st.get(k)
            if v in (None, ""):
                continue
            if k == "temperature":
                parts.append(f"{v} °C")
            elif k == "humidity":
                parts.append(f"{v} %")
            elif k == "power":
                parts.append(f"{v} W")
            elif k == "battery":
                parts.append(f"🔋{v} %")
            elif k in ("contact", "occupancy"):
                parts.append(f"{k} {'yes' if v else 'no'}")
            else:
                parts.append(str(v))
        if "brightness" in st and st.get("state") == "ON":
            parts.insert(1, str(st["brightness"]))
        off = st.get("state") == "OFF"
        self.status("grey" if off else "green", " · ".join(parts[:4]) or "seen")

    async def on_message(self, msg: Msg, send: SendFn) -> None:
        p = msg.get("payload")
        if isinstance(p, bool):
            order: dict[str, Any] = {"state": "ON" if p else "OFF"}
        elif isinstance(p, str) and p.lower() in ("on", "off", "toggle"):
            order = {"state": p.upper()}
        elif isinstance(p, dict) and p:
            order = p
            bad = [k for k, v in p.items() if isinstance(v, float) and not math.isfinite(v)]
            if bad:
                raise ValueError(f"{bad[0]}: a number, got {p[bad[0]]!r}")
        else:
            raise ValueError(
                f'payload: "on", "off", "toggle", true/false or an object such as {{"brightness": 120}}, got {p!r}'
            )
        conn = getattr(self, "_conn", None)
        if conn is None:
            raise ConnectionError(NO_BROKER)
        await conn.publish(f"{self._topic}/set", json.dumps(order), 0, False)


class Z2mDevices(_Z2M):
    """The devices of a Zigbee2MQTT bridge: names, models and what each one does, to find what to use.

    Wire its **broker** port to the MQTT broker node of Zigbee2MQTT's broker.

    ### Outputs
    - **Output** — the list of devices, at deploy and each time it changes (a device paired or renamed):
      `payload` = `[{"name", "model", "vendor", "description", "type", "ieee", "properties"}]`, the coordinator
      left out. `properties` lists what the device reports or takes: `state`, `brightness`, `temperature`…

    ### Configuration
    - **Base topic** — Zigbee2MQTT's base topic, `zigbee2mqtt` by default.

    ### Details
    - Wire it to a Debug node, or a Table widget, to see the names to put in **Zigbee device** nodes.
    - The status counts the devices.
    """

    type = "z2m-devices"
    label = "Zigbee2MQTT devices"
    icon = "list"
    inputs = 0
    outputs = 1
    output_labels: ClassVar[list[str]] = ["devices"]

    class Config(Node.Config):
        base: str = Field(default="zigbee2mqtt", title="Base topic", max_length=200)

        @field_validator("base")
        @classmethod
        def _base(cls, v: str) -> str:
            return _name(v, "base topic")

    async def on_start(self) -> None:
        conn = self._attach()
        if conn is not None:
            await conn.subscribe(f"{self.config.base}/bridge/devices", 0, self._on_mqtt)

    @staticmethod
    def summary(devices: Any) -> list[dict[str, Any]]:
        out = []
        for d in devices if isinstance(devices, list) else []:
            if not isinstance(d, dict) or d.get("type") == "Coordinator":
                continue
            definition = d.get("definition") or {}
            props: list[str] = []
            _properties(definition.get("exposes"), props)
            out.append({
                "name": d.get("friendly_name"),
                "model": definition.get("model"),
                "vendor": definition.get("vendor"),
                "description": definition.get("description"),
                "type": d.get("type"),
                "ieee": d.get("ieee_address"),
                "properties": props,
            })  # fmt: skip
        return out

    def _on_mqtt(self, m: Any) -> None:
        devices = self.summary(self._decode(m))
        self.status("green", f"{len(devices)} devices")
        self.create_task(self.send(self.new_message(devices, topic=self.config.base)))

    async def on_message(self, msg: Msg, send: SendFn) -> None:
        """No input."""


NODES = [Z2mDevice, Z2mDevices]
