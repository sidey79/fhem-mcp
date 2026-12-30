"""Multi-line attributes against a real, throwaway FHEM instance.

Skipped unless FHEM_MCP_TEST_URL points to FHEMWEB (e.g. http://localhost:8083/fhem).
The test defines a dummy, runs "save" and "rereadcfg": never point it at a production FHEM.
"""

from collections.abc import Iterator
import os
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

import pytest

from fhem_mcp.server import FhemMcpServer


URL = os.environ.get("FHEM_MCP_TEST_URL")
DEVICE = "fhemMcpLiveTest"
pytestmark = pytest.mark.skipif(URL is None, reason="FHEM_MCP_TEST_URL is not set")

VALUES = {
    # plain text
    "devStateIcon": "on:ios-on\noff:ios-off",
    "mcpText": (
        "first line\nsecond; with semicolon\n\n# not a comment\n  indented\n\ttab\n"
        "backslash at the end \\\nlast"
    ),
    # Perl
    "stateFormat": "{\n  # comment; with semicolon\n  my $x = 'on';\n  $x\n}",
    "userReadings": "first { 1;\n  2 },\nsecond { 'y' }",
}


def _fhem(command: str) -> str:
    """Test setup only: send a command the MCP server does not offer."""
    with urlopen(f"{URL}?XHR=1", timeout=10) as response:
        token = response.headers.get("X-FHEM-csrfToken", "")
    query = urlencode({"cmd": command, "XHR": 1, "fwcsrf": token})
    with urlopen(f"{URL}?{query}", timeout=30) as response:
        return response.read().decode("utf-8")


@pytest.fixture
def server() -> Iterator[FhemMcpServer]:
    _fhem(f"define {DEVICE} dummy")
    _fhem(f"attr {DEVICE} userattr mcpText:textField-long")
    _fhem("save")
    try:
        yield FhemMcpServer(
            config_root=Path("tests/fixtures"),
            enable_get=True,
            enable_set=True,
            active_runtime_base_url=URL,
        )
    finally:
        _fhem(f"delete {DEVICE}")
        _fhem("save")


def _attributes(server: FhemMcpServer) -> dict[str, str]:
    return server.get_live_device_http(None, DEVICE)["attributes"]


@pytest.mark.parametrize("name", VALUES)
def test_multi_line_attribute_round_trip(server: FhemMcpServer, name: str) -> None:
    value = VALUES[name]

    created = server.set_live_attr_http(DEVICE, name, value)
    assert (created["response"].strip(), created["previous_state"]) == ("", "unset")
    assert _attributes(server)[name] == value

    changes = server.list_changed_devices_http()
    assert [entry["command"] for entry in changes["entries"]] == ["attr"]
    assert changes["devices"] == [DEVICE]

    # Survives writing and re-reading the config.
    _fhem("save")
    _fhem("rereadcfg")
    assert _attributes(server)[name] == value

    removed = server.delete_live_attr_http(DEVICE, name)
    assert removed["previous_value"] == value
    assert name not in _attributes(server)


def test_windows_line_endings_are_stored_as_newlines(server: FhemMcpServer) -> None:
    server.set_live_attr_http(DEVICE, "mcpText", "a\r\nb")
    assert _attributes(server)["mcpText"] == "a\nb"
