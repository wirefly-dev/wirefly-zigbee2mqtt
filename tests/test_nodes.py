"""Zigbee device and Zigbee2MQTT devices, through Wirefly's real MQTT broker node, against tests/fake_z2m.py."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fake_z2m import make_box, press, serve, stop
from pydantic import ValidationError
from wirefly.nodes.mqtt import MqttBroker
from wirefly.testing import NodeHarness

from z2m_nodes import Z2mDevice, Z2mDevices


@pytest.fixture
async def broker():
    box = make_box()
    port = await serve(box)
    b = NodeHarness(MqttBroker, {"address": f"127.0.0.1:{port}"}, node_id="broker")
    await b.start()
    yield box, b.node
    await b.stop()
    await stop(box)


async def wired(cls: type, broker_node: Any, **config: Any) -> NodeHarness:
    h = NodeHarness(cls, config)
    h.node.servers["broker"] = broker_node
    await h.start()
    return h


async def until(cond, timeout: float = 3.0) -> None:
    for _ in range(int(timeout / 0.02)):
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("never happened")


async def test_device_state_comes_out_and_orders_go_in(broker) -> None:
    box, b = broker
    h = await wired(Z2mDevice, b, device="lamp")
    await until(lambda: h.sent)
    assert h.sent[0][1]["payload"] == {"state": "OFF", "brightness": 254, "linkquality": 120}
    assert h.sent[0][1]["topic"] == "lamp" and h.status["color"] == "grey"
    await h.input({"payload": "on"})
    await until(lambda: len(h.sent) == 2)
    assert h.sent[1][1]["payload"]["state"] == "ON" and h.status == {"color": "green", "text": "ON · 254"}
    await h.input({"payload": {"brightness": 80}})
    await h.input({"payload": False})
    await until(lambda: len(h.sent) == 4)
    assert ("zigbee2mqtt/lamp/set", b'{"brightness": 80}') in box["published"]
    assert h.sent[-1][1]["payload"] == {"state": "OFF", "brightness": 80, "linkquality": 120}
    await h.stop()


async def test_property_and_changes_only(broker) -> None:
    box, b = broker
    h = await wired(Z2mDevice, b, device="plug", prop="power")
    await until(lambda: h.sent)
    await h.input({"payload": "toggle"})  # power unchanged: nothing new
    await h.input({"payload": {"power": 40}})
    await until(lambda: len(h.sent) == 2)
    await asyncio.sleep(0.1)
    assert [m["payload"] for _, m in h.sent] == [12.5, 40]
    await h.stop()


async def test_button_actions_every_press(broker) -> None:
    box, b = broker
    h = await wired(Z2mDevice, b, device="button", prop="action")
    await asyncio.sleep(0.2)
    press(box, "button", "single")
    press(box, "button", "single")
    press(box, "button", "double")
    await until(lambda: len(h.sent) == 3)
    assert [m["payload"] for _, m in h.sent] == ["single", "single", "double"]
    await h.stop()


async def test_sensor_status(broker) -> None:
    _, b = broker
    h = await wired(Z2mDevice, b, device="sensor")
    await until(lambda: h.sent)
    assert h.status == {"color": "green", "text": "21.5 °C · 48 % · 🔋90 %"}
    await h.stop()


@pytest.mark.parametrize("payload", ["dim", None, 3, {}, [1], {"brightness": float("nan")}])
async def test_bad_orders(broker, payload: Any) -> None:
    _, b = broker
    h = await wired(Z2mDevice, b)
    with pytest.raises(ValueError):
        await h.input({"payload": payload})
    await h.stop()


async def test_no_broker() -> None:
    h = NodeHarness(Z2mDevice)
    await h.start()
    assert h.status == {"color": "red", "text": "connect an MQTT broker"}
    with pytest.raises(ConnectionError, match="connect an MQTT broker"):
        await h.input({"payload": "on"})


async def test_devices_list(broker) -> None:
    _, b = broker
    h = await wired(Z2mDevices, b)
    await until(lambda: h.sent)
    devices = h.sent[0][1]["payload"]
    assert [d["name"] for d in devices] == ["lamp", "plug", "sensor", "button"]
    assert devices[0]["model"] == "LED1545G12" and devices[2]["properties"] == ["temperature", "humidity", "battery"]
    assert h.status == {"color": "green", "text": "4 devices"}
    await h.stop()


def test_summary_walks_nested_features() -> None:
    devices = [{"friendly_name": "x", "type": "Router", "definition": {"exposes": [
        {"type": "light", "features": [{"property": "state"}, {"property": "brightness"}]}, {"property": "state"}]}}, "junk"]  # fmt: skip
    assert Z2mDevices.summary(devices)[0]["properties"] == ["state", "brightness"]
    assert Z2mDevices.summary("nope") == []


@pytest.mark.parametrize("cfg", [{"device": ""}, {"device": "a/+"}, {"base": "z/#"}])
def test_bad_config(cfg: dict) -> None:
    with pytest.raises(ValidationError):
        Z2mDevice.Config(**cfg)
