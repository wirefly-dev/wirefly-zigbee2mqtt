# Wirefly — Zigbee2MQTT

The Zigbee devices of [Zigbee2MQTT](https://www.zigbee2mqtt.io) as nodes. **Zigbee device** gives a lamp's, a
plug's, a sensor's or a button's state and takes its orders; **Zigbee2MQTT devices** lists what the bridge
knows. Both go through Wirefly's own **MQTT broker** node, so the pack installs nothing.

## Install

In Wirefly: **Manage palette** › **Install**, then pick **Zigbee2MQTT** in the catalogue, or choose *From git* and
give `https://github.com/wirefly-dev/wirefly-zigbee2mqtt`. The nodes appear in the palette's **Home** category.

## Nodes

![A button toggles a lamp, a sensor's temperature, the list of devices](docs/nodes/zigbee2mqtt.png)

Wire each node's **broker** port (at the top) to an **MQTT broker** node with the address of the broker
Zigbee2MQTT publishes to (`mosquitto.local:1883`, for instance).

### Zigbee device

**Device** is the device's friendly name in Zigbee2MQTT. Each state Zigbee2MQTT publishes comes out: the whole
state (`{"state": "ON", "brightness": 254, "linkquality": 120}`), or only **Property** (`temperature`,
`occupancy`, `contact`, `power`, `action`…). With a property, **Changes only** keeps the repeats out; a button's
`action` comes at every press, and never its empty value.

The input is an order: `"on"`, `"off"`, `"toggle"`, `true`/`false`, or an object sent as it is to
`zigbee2mqtt/<device>/set` (`{"brightness": 120}`, `{"state": "ON", "color_temp": 350}`). The status shows the
main values: `ON · 254`, `21.5 °C · 48 % · 🔋90 %`. **Base topic** is Zigbee2MQTT's, `zigbee2mqtt` by default.

### Zigbee2MQTT devices

Lists the devices at deploy and each time one is paired or renamed: `[{"name", "model", "vendor",
"description", "type", "ieee", "properties"}]`. Wire it to a Debug node, or a Table widget, to find the names and
properties to use.

## Example flows

`examples/zigbee2mqtt.yaml`: a button toggles a lamp, a sensor's temperature goes to a debug, and the devices are
listed. Set the broker's address and your devices' names first.

```bash
cp examples/zigbee2mqtt.yaml <project>/flows/
```

## Test flows

`examples/tests` needs no Zigbee: a Function of the same Wirefly runs `tests/fake_z2m.py`, a small MQTT broker
on 127.0.0.1:39261 that plays Zigbee2MQTT with a lamp, a plug, a sensor and a button, and Wirefly's MQTT broker
node connects to it. Six checks: a lamp turned on, a sensor's temperature, a button's press, the list of
devices, a bad order, no broker. **All tests** turns green on the **Tests** page in about ten seconds.

```bash
cp -r examples/tests/{flows,dashboard.yaml,wirefly.yaml} <project>/   # an empty project: they replace its flows
```

## Development

```bash
uv sync
uv run wirefly pack check
uv run ruff check . && uv run ruff format --check .
uv run pytest
uv run python scripts/build_test_flows.py   # writes examples/tests again (also after a change of tests/fake_z2m.py)
```

The CI (`.github/workflows/ci.yml`) runs ruff, `wirefly pack check --head` and the tests against the newest
Wirefly release, on every push and every Monday.
