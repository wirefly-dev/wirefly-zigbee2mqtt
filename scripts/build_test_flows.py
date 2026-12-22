"""Writes examples/tests: the test flows of the pack, run in a real Wirefly (tests/test_flows.py).

No real Zigbee: a Function of the same Wirefly runs tests/fake_z2m.py, an MQTT broker on 127.0.0.1:39261 that
plays Zigbee2MQTT (a lamp, a plug, a sensor, a button), and Wirefly's own MQTT broker node connects to it. Each check is a small flow ending in a Function that gathers what
arrives and decides after SETTLE seconds, a Light on the Tests page, and a link to the Summary tab.

    uv run python scripts/build_test_flows.py
"""

from __future__ import annotations

import json
import shutil
import textwrap
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent / "examples" / "tests"
CHANNEL = "zigbee2mqtt-tests-results"
BASE = "http://127.0.0.1:${WIREFLY_PORT:-1890}"  # the pytest sets WIREFLY_PORT, `wirefly run` too

TABS = {"zigbee": "Zigbee"}


@dataclass
class Check:
    tab: str
    slug: str
    label: str
    nodes: list[dict[str, Any]]  # ids local to the check; a wire to "check" reaches the deciding Function
    verdict: str  # body of verdict(msgs) -> (ok, shown)


def n(id_: str, type_: str, x: int, dy: int, config: dict[str, Any] | None = None, to: list[str] | None = None) -> dict:
    return {"id": id_, "type": type_, "x": x, "y": dy, "config": config or {}, "wires": [to] if to is not None else []}


def inject(payload: Any, to: str, x: int = 0, dy: int = 0, id_: str = "in") -> dict:
    return n(
        id_,
        "inject",
        x,
        dy,
        {
            "name": "send",
            "once": True,
            "payload": payload if isinstance(payload, str) else json.dumps(payload),
        },
        [to],
    )


def fn(id_: str, code: str, to: list[str], x: int, dy: int = 0) -> dict:
    body = textwrap.indent(textwrap.dedent(code).strip(), "    ")
    return n(id_, "function", x, dy, {"name": id_, "code": f"def on_message(msg, send):\n{body}\n"}, to)


PORT = 39261
FAKE = Path(__file__).resolve().parent.parent / "tests" / "fake_z2m.py"
# runs the fake broker once (the first message starts it, the others wait for it), then passes the message on
START = f"""

async def on_message(msg, send):
    fake = global_.get("fake-z2m")
    if fake is None:
        box = make_box()
        fake = {{"box": box, "ready": asyncio.ensure_future(serve(box, {PORT}))}}
        global_.set("fake-z2m", fake)
    await fake["ready"]
    return msg
"""


def start(to: list[str], payload: Any = "null") -> list[dict]:
    return [
        inject(payload, "start"),
        n("start", "function", 150, 0, {"name": "fake Zigbee2MQTT", "code": {"$file": "zigbee/fake-z2m.py"}}, to),
        n("broker", "mqtt-broker", 380, -80, {"name": "fake broker", "address": f"127.0.0.1:{PORT}"}),
    ]


def node(type_: str, x: int = 380, dy: int = 0, broker: bool = True, **config: Any) -> dict:
    nd = {**n("node", type_, x, dy, config), "wires": [["check"]]}
    if broker:
        nd["uses"] = {"broker": "broker"}
    return nd


def catch() -> dict:
    return n("catch", "catch", 600, 60, {"scope": "selected nodes", "nodes": ["node"]}, ["check"])


ERR = "shown = [m.get('error', {}).get('message', 'no error') for m in msgs if 'error' in m]\n"

CHECKS = [
    Check(
        "zigbee",
        "lamp",
        "A lamp turned on says it is on",
        [*start(["node"], '"on"'), node("z2m-device", device="lamp")],
        "states = [m['payload'].get('state') for m in msgs]\nreturn states[:1] == ['OFF'] and 'ON' in states, states",
    ),
    Check(
        "zigbee",
        "sensor",
        "A sensor's temperature comes out",
        [*start([]), node("z2m-device", device="sensor", prop="temperature")],
        "return [m['payload'] for m in msgs] == [21.5], msgs",
    ),
    Check(
        "zigbee",
        "button",
        "A button's press comes out once",
        [
            *start(["press"], {"action": "single", "battery": 80}),
            {
                **n("press", "mqtt-out", 380, 80, {"name": "Zigbee2MQTT: a press", "topic": "zigbee2mqtt/button"}),
                "uses": {"broker": "broker"},
            },
            node("z2m-device", dy=-30, device="button", prop="action"),
        ],
        "return [m['payload'] for m in msgs] == ['single'], msgs",
    ),
    Check(
        "zigbee",
        "devices",
        "The bridge lists its devices",
        [*start([]), node("z2m-devices")],
        "return len(msgs) == 1 and [d['name'] for d in msgs[0]['payload']] == ['lamp', 'plug', 'sensor', 'button'], msgs",
    ),
    Check(
        "zigbee",
        "bad-order",
        "A bad order is an error",
        [*start(["node"], '"dim"'), node("z2m-device"), catch()],
        ERR + "return len(shown) == 1 and 'payload' in shown[0], shown",
    ),
    Check(
        "zigbee",
        "no-broker",
        "No broker is an error",
        [inject('"on"', "node"), node("z2m-device", broker=False), catch()],
        ERR + "return len(shown) == 1 and 'connect an MQTT broker' in shown[0], shown",
    ),
]

CHECK_CODE = """\
import asyncio

LABEL = {label!r}
SETTLE = 9.0  # the broker node retries every 5 s


def verdict(msgs):
{verdict}


MSGS = []  # not in the context, which is kept: the code runs afresh at each start, so a restart runs the check again
RUN = {{}}  # the pending verdict


async def decide(send):
    await asyncio.sleep(SETTLE)
    msgs = MSGS[:]
    try:
        ok, shown = verdict(msgs)
    except Exception as exc:
        ok, shown = False, repr(exc)
    ok = bool(ok)
    node.status("green" if ok else "red", "as expected" if ok else f"got {{shown!r}}"[:120])
    await send({{"payload": shown, "ok": ok, "topic": LABEL}})


def on_message(msg, send):
    MSGS.append(msg)
    if len(MSGS) == 1:
        RUN["task"] = asyncio.ensure_future(decide(send))
"""

SUMMARY_CODE = '''\
TOTAL = {total}


def on_message(msg, send):
    """Counts the results of the checks (one per Light of the Tests page)."""
    results = context.get("results", {{}})
    results[msg["topic"]] = bool(msg.get("ok"))
    context.set("results", results)
    failed = sorted(k for k, ok in results.items() if not ok)
    passed = sum(results.values())
    ok = passed == TOTAL
    text = f"{{passed}}/{{TOTAL}} passed"
    if failed:
        text += " — failed: " + ", ".join(failed)
    elif len(results) < TOTAL:
        text += f" — {{TOTAL - len(results)}} waiting"
    node.status("green" if ok else ("red" if failed else "blue"), text[:120])
    return {{"payload": text, "ok": ok, "topic": "All tests"}}
'''


def dump(path: Path, data: Any) -> None:
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=110))


def build() -> None:
    if ROOT.exists():
        shutil.rmtree(ROOT)
    flows_dir = ROOT / "flows"
    flows_dir.mkdir(parents=True)
    (flows_dir / "zigbee").mkdir()
    (flows_dir / "zigbee" / "fake-z2m.py").write_text(FAKE.read_text().split('"""', 2)[2].lstrip() + START)
    layouts = [
        {"id": "zigbee2mqtt-summary-light", "x": 0, "y": 0, "w": 3, "h": 1},
        {"id": "zigbee2mqtt-summary-text", "x": 3, "y": 0, "w": 9, "h": 1},
    ]
    order = ["zigbee2mqtt-summary"]
    for tab, title in TABS.items():
        (flows_dir / tab).mkdir(exist_ok=True)
        nodes = [n(f"{tab}-report", "link-out", 1380, -90, {"name": "to the summary", "channel": CHANNEL})]
        y = 0
        for c in [c for c in CHECKS if c.tab == tab]:
            base = f"{tab}-{c.slug}"
            label = f"{title} · {c.label}"
            check_id, light_id = f"{base}-check", f"{base}-light"
            local = {node["id"]: f"{base}-{node['id']}" for node in c.nodes} | {"check": check_id}
            for node in c.nodes:
                node = yaml.safe_load(yaml.safe_dump(node))  # a copy
                node["id"] = local[node["id"]]
                node["y"] += y
                node["wires"] = [[local[w] for w in out] for out in node["wires"]]
                if "uses" in node:
                    node["uses"] = {slot: local[i] for slot, i in node["uses"].items()}
                if node["type"] == "catch":
                    node["config"]["nodes"] = [local[i] for i in node["config"]["nodes"]]
                nodes.append(node)
            (flows_dir / tab / f"{base}-check.py").write_text(
                CHECK_CODE.format(label=label, verdict=textwrap.indent(c.verdict, "    "))
            )
            code = {"$file": f"{tab}/{base}-check.py"}
            nodes.append(
                n(
                    check_id,
                    "function",
                    920,
                    y,
                    {"name": f"check: {c.label}", "code": code},
                    [light_id, f"{tab}-report"],
                )
            )
            nodes.append(
                n(light_id, "ui-light", 1150, y, {"name": c.label, "group": "Tests", "label": label, "property": "ok"})
            )
            i = len(layouts) - 2
            layouts.append({"id": light_id, "x": 3 * i % 12, "y": 1 + i // 4, "w": 3, "h": 1})
            y += 160
        dump(flows_dir / f"{tab}.yaml", {"id": tab, "label": title, "nodes": nodes})
        order.append(tab)

    (flows_dir / "zigbee2mqtt-summary").mkdir()
    (flows_dir / "zigbee2mqtt-summary" / "zigbee2mqtt-summary-count.py").write_text(
        SUMMARY_CODE.format(total=len(CHECKS))
    )
    summary = [
        n(
            "zigbee2mqtt-summary-in",
            "link-in",
            0,
            0,
            {"name": "results", "channel": CHANNEL},
            ["zigbee2mqtt-summary-count"],
        ),
        n(
            "zigbee2mqtt-summary-count",
            "function",
            230,
            0,
            {"name": "count the results", "code": {"$file": "zigbee2mqtt-summary/zigbee2mqtt-summary-count.py"}},
            ["zigbee2mqtt-summary-light", "zigbee2mqtt-summary-text"],
        ),
        n(
            "zigbee2mqtt-summary-light",
            "ui-light",
            460,
            0,
            {"name": "All tests", "group": "Tests", "label": "All tests", "property": "ok"},
        ),
        n("zigbee2mqtt-summary-text", "ui-text", 460, 90, {"name": "Results", "group": "Tests", "label": "Results"}),
    ]
    dump(flows_dir / "zigbee2mqtt-summary.yaml", {"id": "zigbee2mqtt-summary", "label": "Summary", "nodes": summary})
    (ROOT / "dashboard.yaml").write_text(
        yaml.safe_dump({"pages": ["Tests"], "layouts": {"Tests": layouts}}, sort_keys=False)
    )
    (ROOT / "wirefly.yaml").write_text(yaml.safe_dump({"name": "zigbee2mqtt-tests", "flows": order}, sort_keys=False))
    print(f"{len(CHECKS)} checks in {len(order)} tabs → {ROOT}")


if __name__ == "__main__":
    build()
