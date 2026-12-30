import json
from pathlib import Path
from unittest.mock import patch

import pytest

from fhem_mcp.__main__ import _build_parser
from fhem_mcp.masking import MASK, is_secret_name, mask_text, mask_value
from fhem_mcp.server import FhemMcpServer
from fhem_mcp.stdio_server import StdioMcpServer


BASE_URL = "http://fhem.local:8083/fhem"

# Every secret below starts with "s3cr", so one assertion covers all of them.
LEAK = "s3cr"

CONFIG = """define bridge HTTPMOD https://admin:s3cr-url@host/api 60
attr bridge password s3cr-attr
attr bridge room Office
attr bridge userPasswd s3cr-multi \\
s3cr-continued
define notify1 notify lamp:on { fhem("set bridge token s3cr-perl") }
setstate bridge 2026-12-28 10:00:00 apiKey s3cr-state
setstate bridge 2026-12-28 10:00:00 .cache s3cr-hidden
attr bridge
"""

LOG = """2026.12.28 10:00:00 3: connect https://user:s3cr-log@host/x
2026.12.28 10:00:01 3: login password=s3cr-kv ok
2026.12.28 10:00:02 5: header Authorization: Basic s3crYmFzaWM=
2026.12.28 10:00:03 2: attr bridge password s3cr-cmd
2026-12-28_10:00:04 bridge token: s3cr-filelog with spaces
2026-12-28_10:00:05 bridge .buffer: s3cr-dotlog
2026.12.28 10:00:06 3: {"client_secret":"s3cr-json","user":"bob"}
2026.12.28 10:00:07 3: done"""


class _Response:
    def __init__(self, body: str = "", lines: list[bytes] | None = None) -> None:
        self.body = body
        self.lines = list(lines or [])
        self.headers: dict[str, str] = {}

    def read(self) -> bytes:
        return self.body.encode("utf-8")

    def readline(self) -> bytes:
        return self.lines.pop(0) if self.lines else b""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _Opener:
    def __init__(self, *responses: _Response) -> None:
        self.responses = list(responses)
        self.urls: list[str] = []

    def open(self, request, *, timeout):
        self.urls.append(request.full_url)
        return self.responses.pop(0)


def _fhem(*responses: _Response):
    return patch("fhem_mcp.server.build_opener", return_value=_Opener(*responses))


def _server(root: Path, **kwargs) -> FhemMcpServer:
    (root / "fhem.cfg").write_text(CONFIG, encoding="utf-8")
    return FhemMcpServer(config_root=root, active_runtime_base_url=BASE_URL, **kwargs)


def _device_json() -> str:
    return json.dumps(
        {
            "Results": [
                {
                    "Name": "bridge",
                    "Internals": {
                        "DEF": "https://admin:s3cr-def@host",
                        "TOKEN": "s3cr-internal",
                        ".secretCache": "s3cr-dot-internal",
                    },
                    "Attributes": {"password": "s3cr-attr", "room": "Office"},
                    "Readings": {
                        "accessToken": {"Value": "s3cr-reading", "Time": "t"},
                        ".session": {"Value": "s3cr-hidden", "Time": "t"},
                        "info": {"Value": "pass=s3cr-kv", "Time": "t"},
                        "state": {"Value": "on", "Time": "t"},
                    },
                    "PossibleSets": "password:textField on off",
                    "PossibleAttrs": "room",
                }
            ]
        }
    )


@pytest.mark.parametrize(
    "name",
    [
        "password", "PASSWD", "userPasswd", "accessToken", "client_secret", "api_key",
        "apiKey", "devicePIN", "pin", "pin1", "auth", "Authorization", "CSRFTOKEN", "pwd",
    ],
)
def test_secret_names(name: str) -> None:
    assert is_secret_name(name)


@pytest.mark.parametrize(
    "name", ["ping", "spinning", "author", "passive", "compass", "bypass", "state", "room"]
)
def test_harmless_names(name: str) -> None:
    assert not is_secret_name(name)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("https://user:p@ss@host/x", "https://***:***@host/x"),
        ("rtsp://:pw@cam", "rtsp://***:***@cam"),
        ("https://host:8083/fhem", "https://host:8083/fhem"),
        ("x?user=a&password=b&c=1", "x?user=a&password=***&c=1"),
        ("url: https://h/?token=abc", "url: https://h/?token=***"),
        ("my %h = ('password' => 'a b');", "my %h = ('password' => '***');"),
        ('{"token": "abc", "n": 1}', '{"token": "***", "n": 1}'),
        ("ATTR bridge password abc def", "ATTR bridge password ***"),
        ("setreading bridge .x abc", "setreading bridge .x ***"),
        ("attr a userattr password:textField", "attr a userattr password:textField"),
        ("attr lamp room Living\r\nstate: on\n", "attr lamp room Living\r\nstate: on\n"),
    ],
)
def test_mask_text(text: str, expected: str) -> None:
    assert mask_text(text) == expected


def test_mask_value() -> None:
    assert mask_value("password", "abc") == MASK
    assert mask_value("state", "on") == "on"
    assert mask_value("password", None) is None


def test_static_tools_do_not_leak(tmp_path: Path) -> None:
    server = _server(tmp_path)
    outputs = [
        server.read_config_file("fhem.cfg"),
        server.get_device("fhem.cfg", "bridge"),
        server.get_device("fhem.cfg", "bridge", "compact", True, True),
        server.get_device("fhem.cfg", "notify1"),
        server.get_device_full("bridge"),
        server.list_attributes("fhem.cfg"),
        server.find_devices_by_attr("fhem.cfg", "password"),
        server.search_config("bridge"),
        server.search_config("bridge", "fhem.cfg"),
        server.validate_config(),
    ]
    for output in outputs:
        assert LEAK not in json.dumps(output)
    # Harmless data and line numbers stay as they are.
    assert server.list_rooms("fhem.cfg") == {"Office": ["bridge"]}
    assert server.validate_config()["errors"][0]["line"] == 9


def test_filters_cannot_probe_secrets(tmp_path: Path) -> None:
    server = _server(tmp_path)
    assert server.search_config("s3cr") == []
    assert server.find_devices_by_attr("fhem.cfg", "password", "s3cr-attr") == []
    for filters in ({"contains": "s3cr"}, {"regex": "password=s"}):
        with _fhem(_Response(), _Response(LOG)):
            assert server.read_live_log_http(None, **filters) == ""


def test_live_config_and_log_do_not_leak(tmp_path: Path) -> None:
    server = _server(tmp_path)
    with _fhem(_Response(), _Response(f"<textarea>{CONFIG}</textarea>")):
        config = server.read_live_config_http(None)
    with _fhem(_Response(), _Response(f"<textarea>{LOG}</textarea>")):
        log = server.read_live_log_http(None)
    with _fhem(_Response(), _Response(LOG)):
        page = server.read_live_log_http(None, response_format="paged", max_lines=2)

    assert LEAK not in config + log + json.dumps(page)
    assert '"user":"bob"' in log
    assert len(log.splitlines()) == len(LOG.splitlines())


def test_paged_cursor_is_built_from_masked_lines(tmp_path: Path) -> None:
    server = _server(tmp_path)
    cursors = []
    for secret in ("1111", "2222"):
        log = f"a pin={secret}\nb"
        with _fhem(_Response(), _Response(log)):
            page = server.read_live_log_http(
                None, response_format="paged", max_lines=1, regex="."
            )
        with _fhem(_Response(), _Response(log)):
            older = server.read_live_log_http(
                None, response_format="paged", max_lines=1, regex=".", cursor=page["next_cursor"]
            )
        assert older["text"] == "a pin=***"
        with _fhem(_Response(), _Response(f"a pin={secret}")):
            single = server.read_live_log_http(None, response_format="paged", max_lines=1)
        cursors.append((page["next_cursor"], single["text"]))
    assert cursors[0] == cursors[1]


def test_live_device_is_masked(tmp_path: Path) -> None:
    server = _server(tmp_path)
    with _fhem(_Response(), _Response(_device_json())):
        device = server.get_live_device_http(None, "bridge")

    assert LEAK not in json.dumps(device)
    assert device["attributes"] == {"password": MASK, "room": "Office"}
    assert device["readings"]["accessToken"]["value"] == MASK
    assert device["readings"]["state"]["value"] == "on"
    assert ".session" not in device["readings"]
    assert ".secretCache" not in device["internals"]
    assert device["possible_sets"] == "password:textField on off"


def _observe(server: FhemMcpServer, **kwargs):
    lines = [
        b'["dummy","bridge","password: s3cr-event"]<br>\n',
        b'["dummy","bridge",".token: s3cr-hidden"]<br>\n',
        b'["Global","global","ATTR bridge token s3cr-attr"]<br>\n',
        b"2026-12-28 10:00:00 dummy bridge url: https://u:s3cr-url@host\n",
        b'["dummy","lamp","on"]<br>\n',
    ]
    opener = _Opener(_Response(), _Response(lines=lines))
    with patch("fhem_mcp.server.build_opener", return_value=opener):
        return server.observe_live_events_http(None, **kwargs), opener.urls[-1]


def test_events_are_masked(tmp_path: Path) -> None:
    result, _ = _observe(_server(tmp_path))
    assert LEAK not in json.dumps(result)
    assert result["event_count"] == 4
    assert result["events"][0]["value"] == MASK


def test_event_filters_cannot_probe_secrets(tmp_path: Path) -> None:
    server = _server(tmp_path)
    for kwargs in (
        {"event_monitor_filter": "password: s"},
        {"event_monitor_filter": r"password: (s|\*\*\*)3"},
        {"event_regex": "s3cr"},
    ):
        result, url = _observe(server, **kwargs)
        assert result["event_count"] == 0
        assert "s3cr" not in url
    result, url = _observe(server, event_monitor_filter="TYPE=dummy")
    assert result["event_count"] == 3
    assert "filter%3D.%2A%3B" in url


def test_get_and_set_responses(tmp_path: Path) -> None:
    server = _server(tmp_path, enable_get=True, enable_set=True)
    for parameters in ("password", "reading .buffer"):
        with _fhem(_Response(), _Response("s3cr-bare")):
            assert server.run_live_get_http("bridge", parameters)["response"] == MASK
    with _fhem(_Response(), _Response("temp 21\npassword: s3cr")):
        assert server.run_live_get_http("bridge", "list")["response"] == "temp 21\npassword: ***"
    with _fhem(_Response(), _Response("token set to s3cr")):
        assert server.run_live_set_http("bridge", "token abc")["response"] == MASK


def test_masked_values_cannot_be_written_back(tmp_path: Path) -> None:
    server = _server(tmp_path, enable_set=True)
    with _fhem() as opener:
        with pytest.raises(ValueError, match="mask placeholder"):
            server.run_live_set_http("bridge", "password ***")
        with pytest.raises(ValueError, match="mask placeholder"):
            server.set_live_attr_http("bridge", "DEF", "https://***:***@host")
    opener.assert_not_called()


def test_attribute_change_does_not_return_the_old_secret(tmp_path: Path) -> None:
    server = _server(tmp_path, enable_set=True)
    with _fhem(_Response(), _Response(_device_json()), _Response()):
        result = server.set_live_attr_http("bridge", "password", "s3cr-new")
    assert LEAK not in json.dumps(result)
    assert (result["previous_state"], result["previous_value"]) == ("set", MASK)


def test_unsaved_changes_are_masked(tmp_path: Path) -> None:
    server = _server(tmp_path, enable_get=True)
    response = "Last unsaved structural changes:\n  attr bridge password s3cr-changed"
    with _fhem(_Response(), _Response(response)):
        result = server.list_changed_devices_http()
    assert result["entries"][0]["detail"] == "bridge password ***"
    assert result["devices"] == ["bridge"]


def test_stdio_masks_tool_results_and_errors(tmp_path: Path) -> None:
    _server(tmp_path)
    stdio = StdioMcpServer(config_root=tmp_path)
    request = {
        "id": 1,
        "method": "tools/call",
        "params": {"name": "read_config_file", "arguments": {"relative_path": "fhem.cfg"}},
    }
    assert LEAK not in json.dumps(stdio._handle_request(request))

    with patch.object(stdio.backend, "read_config_file", side_effect=OSError("https://u:s3cr@h")):
        assert LEAK not in json.dumps(stdio._handle_request(request))


def test_masking_can_be_switched_off(tmp_path: Path) -> None:
    server = _server(tmp_path, mask_secrets=False, enable_set=True)
    assert server.read_config_file("fhem.cfg") == CONFIG
    with _fhem(_Response(), _Response(_device_json())):
        device = server.get_live_device_http(None, "bridge")
    assert device["readings"][".session"]["value"] == "s3cr-hidden"
    result, url = _observe(server, event_monitor_filter="bridge")
    assert result["events"][0]["value"] == "s3cr-event"
    assert "filter%3Dbridge" in url
    with _fhem(_Response(), _Response()):
        server.run_live_set_http("bridge", "password ***")


def test_cli_switch_defaults_to_on() -> None:
    parser = _build_parser()
    base = ["--config-root", "."]
    assert parser.parse_args([*base, "mcp-stdio"]).mask_secrets is True
    assert parser.parse_args([*base, "--no-mask-secrets", "mcp-stdio"]).mask_secrets is False
    assert StdioMcpServer(config_root=Path(".")).backend.mask_secrets is True
    assert StdioMcpServer(config_root=Path("."), mask_secrets=False).backend.mask_secrets is False


@pytest.mark.parametrize(
    "text",
    [
        "password=ab;s3cr",
        "password: ab)s3cr",
        "login password: my s3cr phrase",
        'password="s3cr abc',
        "2026.12.28 10:00:00 3: set by attr bridge password s3cr",
        "attr bridge \\\n  password s3cr",
        "attr bridge password \\\n  s3cr",
        "https://ghp_s3cr@github.com/x",
        "http://u:s3/cr@host",
        "Authorization: ApiKey s3cr1234",
        "Cookie: a=1; SID=s3cr",
        "attr x passwort s3cr",
        "attr x Kennwort s3cr",
        "attr x userpw s3cr",
        "attr x mqttpass s3cr",
        "attr x userpin s3cr",
        "attr x hmKey s3cr",
        "attr x aesKey s3cr",
    ],
)
def test_review_leaks(text: str) -> None:
    masked = mask_text(text)
    assert "s3" not in masked
    assert len(masked.splitlines()) == len(text.splitlines())


@pytest.mark.parametrize(
    "text",
    [
        "attr x userattr password:textField token:textField",
        "attr x widgetOverride password:textField",
        "http://host:8083/path@v2",
        "stateFormat *** Alarm ***",
    ],
)
def test_review_harmless_text_is_kept(text: str) -> None:
    assert mask_text(text) == text
    assert mask_value("userattr", "password:textField") == "password:textField"


def test_secret_in_perl_code_does_not_swallow_the_block() -> None:
    code = (
        'define n notify a:b { my $token = ReadingsVal("a","b","");; \\\n'
        '  Log 1, "harmless";; \\\n'
        "}"
    )
    masked = mask_text(code)
    assert '  Log 1, "harmless";; \\\n}' in masked


def test_trailing_backslash_and_enclosing_quote_survive() -> None:
    assert mask_text("x?token=abc\\\nnext").startswith("x?token=***\\\n")
    assert mask_text('{Log 1, "password=abc def"}') == '{Log 1, "password=***"}'


def test_hidden_reading_get_and_harmless_mask_input(tmp_path: Path) -> None:
    server = _server(tmp_path, enable_get=True, enable_set=True)
    for name in ("._secretcache", ".1abc"):
        with _fhem(_Response(), _Response("s3cr-bare")):
            assert server.run_live_get_http("bridge", f"reading {name}")["response"] == MASK
    with _fhem(_Response(), _Response(_device_json()), _Response()):
        server.set_live_attr_http("bridge", "stateFormat", "*** Alarm ***")
    for attribute, value in (("DEF", "Bearer ***"), ("password", "a***"), ("comment", "***")):
        with pytest.raises(ValueError, match="mask placeholder"):
            server.set_live_attr_http("bridge", attribute, value)


def test_unmasked_json_event_keeps_its_raw_payload(tmp_path: Path) -> None:
    line = '["dummy","lamp","on","extra"]'
    opener = _Opener(_Response(), _Response(lines=[line.encode() + b"\n"]))
    with patch("fhem_mcp.server.build_opener", return_value=opener):
        result = _server(tmp_path).observe_live_events_http(None)
    assert result["events"][0]["raw"] == line


MULTI_LINE_SECRET = "{\n  my %h = (password =>\n    '" + LEAK + "-multi');\n  1\n}"


def test_multi_line_values_are_masked(tmp_path: Path) -> None:
    server = _server(tmp_path, enable_set=True)
    with _fhem(_Response(), _Response(_device_json()), _Response()):
        result = server.set_live_attr_http("bridge", "userReadings", MULTI_LINE_SECRET)
    assert LEAK not in json.dumps(result)
    # As with "\\"-continued config lines, everything after the open key is masked.
    assert result["value"] == "{\n  my %h = (password =>\n***\n***\n***"


def test_multi_line_value_of_a_secret_attribute_is_masked(tmp_path: Path) -> None:
    server = _server(tmp_path, enable_get=True)
    response = f"Last unsaved structural changes:\n  attr bridge password {LEAK}\n{LEAK}-second\n"
    with _fhem(_Response(), _Response(response)):
        result = server.list_changed_devices_http()
    assert LEAK not in json.dumps(result)
    assert result["devices"] == ["bridge"]


def test_masked_multi_line_values_cannot_be_written_back(tmp_path: Path) -> None:
    server = _server(tmp_path, enable_set=True)
    with _fhem() as opener:
        with pytest.raises(ValueError, match="mask placeholder"):
            server.set_live_attr_http("bridge", "userReadings", "{\n  my %h = (password =>\n***\n}")
    opener.assert_not_called()


@pytest.mark.parametrize(
    "value",
    (
        # The line with the open key already ends in a backslash.
        f"password => \\\n'{LEAK}'",
        f"password => \\\\\n'{LEAK}'",
        # Something follows the key, but the value is not complete.
        f"password => (\n '{LEAK}')",
        f"password => [\n '{LEAK}' ]",
        f"password => {{\n a => '{LEAK}' }}",
        f"password => # see below\n'{LEAK}'",
        f"password => 'ab' .\n'{LEAK}'",
        f"password => $prefix . # joined\n'{LEAK}'",
        # A secret command whose value continues on the next line.
        f"fhem('set x password '.\n'{LEAK}');;",
        f"fhem('set x password\n{LEAK}');;",
        f"set x password abc\n{LEAK}",
        # An escaped quote does not close the command.
        f'fhem("set x password \\"ab\n{LEAK}");;',
        # The concatenation operator starts the next line.
        f"fhem('set x password ab'\n . '{LEAK}');;",
        f"password => 'ab'\n . '{LEAK}'",
    ),
)
def test_secrets_spanning_lines_are_masked(value: str) -> None:
    assert LEAK not in mask_value("userReadings", value)


@pytest.mark.parametrize(
    "command",
    ("fhem('set x password abc');;", "fhem(\"set x password abc\")", "set x password abc;;"),
)
def test_a_closed_secret_command_keeps_the_following_lines(command: str) -> None:
    value = f"{{\n  {command}\n  Log 1, 'fertig';;\n}}"
    masked = mask_value("stateFormat", value)
    assert "abc" not in masked
    assert masked.endswith("\n  Log 1, 'fertig';;\n}")


def _unsaved(tmp_path: Path, body: str) -> dict:
    server = _server(tmp_path, enable_get=True)
    with _fhem(_Response(), _Response(f"Last unsaved structural changes:\n{body}")):
        return server.list_changed_devices_http()


def test_open_secret_is_kept_across_a_wrongly_split_change(tmp_path: Path) -> None:
    result = _unsaved(tmp_path, f"  attr n1 x password =>\n  set '{LEAK}'\n  attr {LEAK} y\n")
    assert LEAK not in json.dumps(result)
    assert result["devices"] == ["n1"]


def test_truncated_change_does_not_mask_the_next_one(tmp_path: Path) -> None:
    result = _unsaved(tmp_path, "  attr n1 x password =>...\n  attr lamp room Kitchen\n")
    assert result["entries"][1] == {"command": "attr", "device": "lamp", "detail": "lamp room Kitchen"}


def test_indented_commands_inside_braces_are_not_new_changes(tmp_path: Path) -> None:
    result = _unsaved(tmp_path, "  attr n1 stateFormat {\n  set x on\n  delete y\n}\n  define z\n")
    assert [entry["command"] for entry in result["entries"]] == ["attr", "define"]
    assert result["devices"] == ["n1"]


def test_open_secret_command_is_kept_across_a_wrongly_split_change(tmp_path: Path) -> None:
    body = f"  attr n1 x fhem('set y password '.\n  set '{LEAK}');\n"
    assert LEAK not in json.dumps(_unsaved(tmp_path, body))


def test_many_secret_keys_on_one_line_are_checked_in_linear_time() -> None:
    with patch("fhem_mcp.masking._is_unfinished", return_value=False) as check:
        mask_text('"token":"abc",' * 100)
    assert check.call_count <= 2
