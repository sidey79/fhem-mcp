import io
import json
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest

from fhem_mcp.server import FhemMcpServer, RejectRedirectHandler
from fhem_mcp.stdio_server import StdioMcpServer

BASE_URL = "http://fhem.local:8083/fhem"
COMMAND = "jsonlist2 .* TYPE alias room genericDeviceType"
DEVICES = {
    "wz.Lampe": ("HUEDevice", {"alias": "Stehlampe", "room": "Wohnzimmer,Haus->Küche", "genericDeviceType": "light"}),
    "sw1": ("dummy", {"alias": "Licht Küche", "room": "Küche", "genericDeviceType": "switch"}),
    "thermo": ("MQTT2_DEVICE", {"room": "Küchenzeile"}),
    "plain": ("dummy", {}),
}
CASES = [
    ({}, ["plain", "sw1", "thermo", "wz.Lampe"]),
    ({"name_contains": "LAMPE"}, ["wz.Lampe"]),
    ({"name_contains": "sw"}, ["sw1"]),
    ({"name_contains": "licht"}, ["sw1"]),
    ({"room": "KÜCHE"}, ["sw1"]),
    ({"room": "haus->küche"}, ["wz.Lampe"]),
    ({"room": "Wohnzimmer"}, ["wz.Lampe"]),
    ({"type": "Dummy"}, ["plain", "sw1"]),
    ({"type": "dum"}, []),
    ({"generic_device_type": "Light"}, ["wz.Lampe"]),
    ({"type": "dummy", "room": "Küche"}, ["sw1"]),
    ({"type": "HUEDevice", "room": "Küche"}, []),
]


class _Response:
    headers: dict[str, str] = {}

    def __init__(self, body: str) -> None:
        self.body = body

    def read(self) -> bytes:
        return self.body.encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _Opener:
    def __init__(self, body: str) -> None:
        self.body = body
        self.urls: list[str] = []

    def open(self, request, *, timeout):
        self.urls.append(request.full_url)
        return _Response(self.body)


def _result(name: str, device_type: str, attributes: dict[str, str], readings=None) -> dict:
    return {
        "Name": name, "Internals": {"TYPE": device_type},
        "Readings": readings or {}, "Attributes": attributes,
    }


def _body(*results: dict) -> str:
    if not results:
        results = tuple(_result(name, *data) for name, data in DEVICES.items())
    return json.dumps({"Results": results, "totalResultsReturned": len(results)})


def _live(body: str | None = None, **kwargs):
    server = FhemMcpServer(config_root=Path("tests/fixtures"))
    opener = _Opener(_body() if body is None else body)
    with patch("fhem_mcp.server.build_opener", return_value=opener):
        result = server.list_live_devices_http(BASE_URL, fwcsrf="tok", **kwargs)
    return result, opener.urls


def _config(root: Path) -> FhemMcpServer:
    lines = []
    for name, (device_type, attributes) in DEVICES.items():
        lines.append(f"define {name} {device_type}")
        lines.extend(f"attr {name} {key} {value}" for key, value in attributes.items())
    (root / "fhem.cfg").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return FhemMcpServer(config_root=root)


@pytest.mark.parametrize(("filters", "expected"), CASES)
def test_filters_match_the_same_devices_in_config_and_live(tmp_path, filters, expected) -> None:
    server = _config(tmp_path)
    full = server.list_devices("fhem.cfg", **filters)
    table = server.list_devices("fhem.cfg", format="table", **filters)
    live, _ = _live(**filters)

    assert sorted(device["name"] for device in full) == expected
    assert sorted(row[0] for row in table["rows"]) == expected
    assert [row[0] for row in live["rows"]] == expected


def test_output_contains_alias_room_and_generic_device_type(tmp_path) -> None:
    device = _config(tmp_path).list_devices("fhem.cfg", name_contains="stehlampe")[0]
    assert device["alias"] == "Stehlampe"
    assert device["room"] == "Wohnzimmer,Haus->Küche"
    assert device["generic_device_type"] == "light"

    live, _ = _live(name_contains="stehlampe")
    assert live["columns"] == ["name", "type", "alias", "room", "genericDeviceType"]
    assert live["rows"] == [
        ["wz.Lampe", "HUEDevice", "Stehlampe", "Wohnzimmer,Haus->Küche", "light"]
    ]


def test_config_uses_last_value_of_a_repeated_attribute(tmp_path) -> None:
    (tmp_path / "fhem.cfg").write_text(
        "define a dummy\nattr a room Old\nattr a room New\n", encoding="utf-8"
    )
    server = FhemMcpServer(config_root=tmp_path)
    assert server.list_devices("fhem.cfg", room="Old") == []
    assert server.list_devices("fhem.cfg", room="New")[0]["room"] == "New"


@pytest.mark.parametrize("name", ["name_contains", "room", "type", "generic_device_type"])
def test_blank_filter_is_rejected_before_any_request(tmp_path, name) -> None:
    server = _config(tmp_path)
    with patch("fhem_mcp.server.build_opener") as build_opener:
        for call in (
            lambda: server.list_devices("fhem.cfg", **{name: " "}),
            lambda: server.list_live_devices_http(BASE_URL, **{name: ""}),
        ):
            with pytest.raises(ValueError, match=name):
                call()
    build_opener.assert_not_called()


def test_pagination_keeps_the_filter(tmp_path) -> None:
    server = _config(tmp_path)
    for fetch in (
        lambda **kw: server.list_devices("fhem.cfg", format="table", **kw),
        lambda **kw: _live(**kw)[0],
    ):
        first = fetch(type="dummy", limit=1)
        second = fetch(type="dummy", limit=1, cursor=first["next_cursor"])
        assert first["truncated"] is True and second["truncated"] is False
        assert {first["rows"][0][0], second["rows"][0][0]} == {"sw1", "plain"}


@pytest.mark.parametrize("limit", [0, 501])
def test_live_limit_is_bounded(limit) -> None:
    with pytest.raises(ValueError, match="limit"):
        _live(limit=limit)


@pytest.mark.parametrize("value", ["x", "TYPE=x;shutdown", ".*", "a b\nset lamp on"])
def test_filter_values_never_reach_fhem(value) -> None:
    _, urls = _live(name_contains=value, room=value, type=value, generic_device_type=value)
    assert len(urls) == 1
    assert parse_qs(urlsplit(urls[0]).query) == {
        "cmd": [COMMAND], "XHR": ["1"], "fwcsrf": ["tok"],
    }


def test_live_ignores_readings_named_like_attributes() -> None:
    body = _body(_result("a", "dummy", {}, {"room": {"Value": "Küche", "Time": "t"}}))
    assert _live(body, room="Küche")[0]["rows"] == []
    assert _live(body)[0]["rows"] == [["a", "dummy", None, None, None]]


@pytest.mark.parametrize(
    "body",
    ["no json", "{}", '{"Results":["x"]}', '{"Results":[{"Name":1}]}',
     '{"Results":[{"Name":"a","Attributes":[]}]}'],
)
def test_live_rejects_malformed_responses(body) -> None:
    with pytest.raises(ValueError):
        _live(body)


def test_live_uses_the_redirect_rejecting_opener() -> None:
    server = FhemMcpServer(config_root=Path("tests/fixtures"))
    opener = _Opener(_body())
    with patch("fhem_mcp.server.build_opener", return_value=opener) as build_opener:
        server.list_live_devices_http(BASE_URL, fwcsrf="tok")
    assert isinstance(build_opener.call_args.args[0], RejectRedirectHandler)


def test_search_does_not_leak_or_probe_secrets(tmp_path) -> None:
    alias = "Cam https://admin:s3cr-url@host token=s3cr-kv"
    (tmp_path / "fhem.cfg").write_text(
        f"define cam dummy\nattr cam alias {alias}\n", encoding="utf-8"
    )
    server = FhemMcpServer(config_root=tmp_path)
    body = _body(_result("cam", "dummy", {"alias": alias}))

    outputs = [
        server.list_devices("fhem.cfg", name_contains="cam"),
        server.list_devices("fhem.cfg", format="table", name_contains="cam"),
        _live(body, name_contains="cam")[0],
    ]
    for output in outputs:
        assert "***" in json.dumps(output)
        assert "s3cr" not in json.dumps(output)
    assert server.list_devices("fhem.cfg", name_contains="s3cr") == []
    assert _live(body, name_contains="s3cr")[0]["rows"] == []


def test_mcp_roundtrip_for_both_tools() -> None:
    server = StdioMcpServer(
        config_root=Path("tests/fixtures"), active_runtime_base_url=BASE_URL
    )

    def call(name: str, arguments: dict) -> dict:
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                   "params": {"name": name, "arguments": arguments}}
        out = io.StringIO()
        with patch("fhem_mcp.server.build_opener", return_value=_Opener(_body())):
            server.run(io.StringIO(json.dumps(request) + "\n"), out)
        return json.loads(out.getvalue())

    config = call("list_devices", {"relative_path": "fhem.cfg", "generic_device_type": "light"})
    assert [d["name"] for d in json.loads(config["result"]["content"][0]["text"])] == ["tempSensor"]
    live = call("list_live_devices_http", {"name_contains": "licht", "limit": 5})
    assert json.loads(live["result"]["content"][0]["text"])["rows"][0][0] == "sw1"
    assert "error" in call("list_live_devices_http", {"devspec": "TYPE=dummy"})
