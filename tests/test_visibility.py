from __future__ import annotations

from base64 import b64encode
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
from urllib.parse import parse_qs, urlsplit

import pytest

from fhem_mcp.__main__ import main
from fhem_mcp.mcp_schema import TOOL_DEFINITIONS
from fhem_mcp.server import FhemMcpServer
from fhem_mcp.stdio_server import StdioMcpServer
from fhem_mcp.visibility import DeviceFacts, Devspec, VisibilitySettings

HIDDEN = "siren"


class FakeFhem:
    """Just enough FHEMWEB to answer the commands fhem-mcp sends."""

    def __init__(self) -> None:
        self.devices: dict[str, dict[str, object]] = {}
        self.commands: list[str] = []
        self.informs: list[str] = []
        self.changes = "No structural changes."
        self.page = "<textarea>2026.01.01 10:00:00 1: siren on\npassword=geheim</textarea>"
        self.events: list[str] = []
        self.credentials: str | None = None
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                expected = fake.credentials
                if expected and self.headers.get("Authorization") != "Basic " + b64encode(
                    expected.encode()
                ).decode():
                    self.send_response(401)
                    self.end_headers()
                    return
                query = parse_qs(urlsplit(self.path).query)
                self.send_response(200)
                self.send_header("X-FHEM-csrfToken", "token")
                self.end_headers()
                if "inform" in query:
                    fake.informs.append(query["inform"][0])
                    body = "".join(f"{line}\n" for line in fake.events)
                else:
                    body = fake.answer(query.get("cmd", [""])[0])
                self.wfile.write(body.encode())

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/fhem"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def add(self, name: str, device_type: str = "dummy", **attributes: str) -> None:
        self.devices[name] = {"type": device_type, "attributes": attributes}

    def answer(self, command: str) -> str:
        if not command:
            return ""
        self.commands.append(command)
        if command.startswith("jsonlist2"):
            wanted = command.split()[1]
            results = [
                {
                    "Name": name,
                    "Internals": {"TYPE": device["type"]},
                    "Attributes": device["attributes"],
                    "Readings": {},
                }
                for name, device in self.devices.items()
                if wanted in (".*", name) or wanted == f"TYPE={device['type']}"
            ]
            return json.dumps({"Results": results})
        if command == "save ?":
            return self.changes
        if command.startswith("style edit"):
            return self.page
        return "ok"

    def sent(self, *prefixes: str) -> list[str]:
        return [command for command in self.commands if command.startswith(prefixes)]


@pytest.fixture
def fhem():
    fake = FakeFhem()
    fake.add("lamp", room="Küche,Licht")
    fake.add("siren", room="Flur", group="Alarm")
    fake.add("sensor", "HUEDevice", room="Bad")
    fake.add("Log", "FileLog", room="Küche")
    fake.add("global", "Global")
    yield fake
    fake.httpd.shutdown()
    fake.httpd.server_close()


@pytest.fixture
def root(tmp_path):
    (tmp_path / "fhem.cfg").write_text(
        "# the siren lives in the hall\n"
        "define lamp dummy\n"
        "attr lamp room Küche,Licht\n"
        "define siren dummy siren-definition\n"
        "attr siren group Alarm\n"
        "attr siren room Flur\n"
        "attr siren alias siren-alias \\\n"
        "siren-continued\n"
        "define Log FileLog ./log/x.log lamp\n"
        "attr Log room Küche\n"
        "include sub.cfg\n",
        encoding="utf-8",
    )
    (tmp_path / "sub.cfg").write_text(
        "define sensor HUEDevice 1\nattr sensor room Bad\n", encoding="utf-8"
    )
    return tmp_path


def settings(environ=None, **options) -> VisibilitySettings:
    options.setdefault("hidden_devices", "group=Alarm")
    result = VisibilitySettings.from_options(environ or {}, **options)
    assert result is not None
    return result


def make_server(root, fhem=None, environ=None, mask=True, **options) -> FhemMcpServer:
    return FhemMcpServer(
        root,
        enable_get=fhem is not None,
        enable_set=fhem is not None,
        active_runtime_base_url=None if fhem is None else fhem.url,
        mask_secrets=mask,
        visibility=settings(environ, **options),
    )


def names(server: FhemMcpServer, relative_path: str = "fhem.cfg") -> set[str]:
    return {device["name"] for device in server.list_devices(relative_path)}


# --- devspec -----------------------------------------------------------------

FACTS = DeviceFacts("HUEDevice", "Küche,Living Room", "Licht")


@pytest.mark.parametrize(
    ("devspec", "expected"),
    [
        ("lamp", True),
        ("lam", False),
        ("la.*", True),
        ("LAMP", False),
        ("NAME=lamp", True),
        ("TYPE=HUE.*", True),
        ("TYPE=HUE", False),
        ("room=Küche", True),
        ("room=Living Room", True),
        ("room=Living", False),
        ("room=Bad|Küche", True),
        ("group=Licht", True),
        ("group=Alarm", False),
        ("other,lamp", True),
        ("TYPE=HUEDevice:FILTER=room=Küche", True),
        ("TYPE=HUEDevice:FILTER=room=Keller", False),
    ],
)
def test_devspec_forms(devspec: str, expected: bool) -> None:
    assert Devspec(devspec, "hidden-devices").matches("lamp", FACTS) is expected


def test_device_without_room_matches_no_room_expression() -> None:
    assert not Devspec("room=.*", "hidden-devices").matches("lamp", DeviceFacts("dummy"))


@pytest.mark.parametrize(
    "devspec",
    [
        "", "lamp,", "room=", "[", "room=a)|(b", "alias=x", "state=on", "TYPE!=HUE",
        "room~Bad", "a<1", "i:TYPE=x", "r:state=on", "a:room=x", "{Perl}", "x.{1,3}",
        "lamp:FILTER=",
    ],
)
def test_unsupported_devspec_is_a_startup_error(devspec: str) -> None:
    with pytest.raises(ValueError, match="hidden-devices"):
        settings(hidden_devices=devspec)


def test_hidden_wins_over_visible(root) -> None:
    server = make_server(root, visible_devices="lamp,siren", hidden_devices="siren")

    assert names(server) == {"lamp"}


def test_environment_and_command_line_precedence() -> None:
    environ = {"FHEM_MCP_HIDDEN_DEVICES": "a", "FHEM_MCP_ALLOW_UNFILTERED_LOGS": "yes"}

    from_env = VisibilitySettings.from_options(environ)
    assert from_env.policy.hidden.matches("a", DeviceFacts())
    assert from_env.allow_unfiltered_logs
    overridden = VisibilitySettings.from_options(
        environ, hidden_devices="b", allow_unfiltered_logs=False
    )
    assert not overridden.policy.hidden.matches("a", DeviceFacts())
    assert not overridden.allow_unfiltered_logs
    assert VisibilitySettings.from_options({}) is None


@pytest.mark.parametrize(
    "environ",
    [
        {"FHEM_MCP_ALLOW_UNFILTERED_LOGS": "maybe"},
        {"FHEM_MCP_HIDDEN_DEVICES": ""},
        {"FHEM_MCP_HIDDEN_DEVICES": "a", "FHEM_MCP_FILTER_USERNAME": "u"},
    ],
)
def test_invalid_environment_is_an_error(environ) -> None:
    with pytest.raises(ValueError):
        VisibilitySettings.from_options(environ)


def test_invalid_devspec_stops_the_command_line(root, monkeypatch, capsys) -> None:
    monkeypatch.setattr(
        "sys.argv",
        ["fhem-mcp", "--config-root", str(root), "--hidden-devices", "alias=x", "list_config_files"],
    )

    with pytest.raises(SystemExit):
        main()
    assert "hidden-devices" in capsys.readouterr().err


def test_element_without_a_match_warns_once(root, capsys) -> None:
    server = make_server(root, hidden_devices="group=Alarm,room=Kueche")

    server.list_rooms()
    server.list_rooms()

    assert capsys.readouterr().err.count("no device matches hidden-devices: 'room=Kueche'") == 1


# --- consistency of config and live view -------------------------------------


def seen_by_both(server: FhemMcpServer, name: str) -> tuple[bool, bool]:
    return (
        name in names(server),
        server.get_live_device_http(None, name) is not None,
    )


def test_both_views_pass(root, fhem) -> None:
    assert seen_by_both(make_server(root, fhem), "lamp") == (True, True)


@pytest.mark.parametrize("changed", ["config", "live"])
def test_hidden_in_one_view_hides_in_both(root, fhem, changed: str) -> None:
    if changed == "live":
        fhem.add("lamp", room="Küche", group="Alarm")
    else:
        with (root / "fhem.cfg").open("a", encoding="utf-8") as handle:
            handle.write("attr lamp group Alarm\n")

    assert seen_by_both(make_server(root, fhem), "lamp") == (False, False)


@pytest.mark.parametrize("changed", ["config", "live"])
def test_allow_list_must_pass_in_both_views(root, fhem, changed: str) -> None:
    if changed == "live":
        fhem.add("lamp", room="Keller")
    else:
        with (root / "fhem.cfg").open("a", encoding="utf-8") as handle:
            handle.write("attr lamp room Keller\n")
    server = make_server(root, fhem, visible_devices="room=Küche", hidden_devices=None)

    assert seen_by_both(server, "lamp") == (False, False)


def test_new_config_device_and_live_only_device(root, fhem) -> None:
    with (root / "sub.cfg").open("a", encoding="utf-8") as handle:
        handle.write("define fresh dummy\n")
    fhem.add("unsaved")
    fhem.add("unsavedAlarm", group="Alarm")
    server = make_server(root, fhem)

    assert "fresh" in names(server)
    assert server.get_live_device_http(None, "fresh") is None
    assert server.get_live_device_http(None, "unsaved") is not None
    assert server.get_live_device_http(None, "unsavedAlarm") is None


def test_included_file_uses_the_rooms_of_the_root_file(root) -> None:
    with (root / "fhem.cfg").open("a", encoding="utf-8") as handle:
        handle.write("attr sensor group Alarm\n")

    assert names(make_server(root), "sub.cfg") == set()


def test_devices_outside_the_include_tree_are_hidden(root) -> None:
    (root / "loose.cfg").write_text("define loose dummy\n", encoding="utf-8")

    assert names(make_server(root), "loose.cfg") == set()


@pytest.mark.parametrize("line", ["include missing.cfg", "include ../outside.cfg"])
def test_unreadable_include_is_an_error(root, line: str) -> None:
    with (root / "fhem.cfg").open("a", encoding="utf-8") as handle:
        handle.write(f"{line}\n")

    with pytest.raises(ValueError, match="visibility filter"):
        names(make_server(root))


def test_missing_root_file_is_an_error(root) -> None:
    with pytest.raises(ValueError, match="visibility filter"):
        names(make_server(root, root_config="other.cfg"))


# --- without a live view -----------------------------------------------------


def test_unreachable_fhem_falls_back_to_the_config(root, fhem, capsys) -> None:
    server = make_server(root, fhem)
    fhem.httpd.shutdown()
    fhem.httpd.server_close()

    assert names(server) == {"lamp", "Log", "sensor"}
    assert "not reachable" in capsys.readouterr().err
    with pytest.raises(OSError):
        server.get_live_device_http(None, "lamp")


def test_login_failure_is_an_error(root, fhem) -> None:
    fhem.credentials = "user:right"

    with pytest.raises(ValueError, match="HTTP 401"):
        names(make_server(root, fhem))


def test_unintelligible_answer_is_an_error(root, fhem) -> None:
    fhem.answer = lambda command: "<html>login</html>"

    with pytest.raises(ValueError, match="jsonlist2"):
        names(make_server(root, fhem))


def test_operator_credentials_are_used_for_the_filter(root, fhem, tmp_path) -> None:
    fhem.credentials = "filter:pw"
    password_file = tmp_path / "password"
    password_file.write_text("pw\n", encoding="utf-8")
    environ = {
        "FHEM_MCP_FILTER_USERNAME": "filter",
        "FHEM_MCP_FILTER_PASSWORD_FILE": str(password_file),
    }

    assert "lamp" in names(make_server(root, fhem, environ))


# --- every tool --------------------------------------------------------------

# One entry per tool: how to ask it about everything, including the hidden device.
TOOL_CALLS: dict[str, list[dict[str, object]]] = {
    "list_config_files": [{}],
    "read_config_file": [{"relative_path": "fhem.cfg"}],
    "list_devices": [{"relative_path": "fhem.cfg"}, {"relative_path": "fhem.cfg", "format": "table"}],
    "read_live_config_http": [{}],
    "read_live_log_http": [{}],
    "list_live_logs_http": [{}],
    "list_live_devices_http": [{}],
    "get_live_device_http": [{"device_name": HIDDEN}],
    "run_live_get_http": [{"device_name": HIDDEN, "get_parameters": "x"}],
    "run_live_set_http": [{"device_name": HIDDEN, "set_parameters": "on"}],
    "set_live_attr_http": [{"device_name": HIDDEN, "attribute_name": "room", "value": "x"}],
    "delete_live_attr_http": [{"device_name": HIDDEN, "attribute_name": "room"}],
    "list_changed_devices_http": [{}],
    "observe_live_events_http": [{"duration_seconds": 1}],
    "get_device": [{"relative_path": "fhem.cfg", "device_name": HIDDEN}],
    "list_groups": [{}, {"relative_path": "fhem.cfg"}],
    "list_rooms": [{}, {"relative_path": "fhem.cfg"}],
    "list_attributes": [{"relative_path": "fhem.cfg"}],
    "find_devices_by_attr": [{"relative_path": "fhem.cfg", "attribute": "room"}],
    "find_devices_by_type": [{"relative_path": "fhem.cfg", "device_type": "dummy"}],
    "list_includes": [{"relative_path": "fhem.cfg"}],
    "list_config_summary": [{}],
    "search_config": [{"pattern": "siren"}, {"pattern": "", "relative_path": "fhem.cfg"}],
    "validate_config": [{}],
    "get_device_full": [{"device_name": HIDDEN}],
}
BLOCKED_TOOLS = {"read_config_file", "read_live_config_http", "read_live_log_http", "list_live_logs_http"}


def test_every_tool_has_a_filter_case() -> None:
    assert set(TOOL_CALLS) == set(TOOL_DEFINITIONS)


@pytest.mark.parametrize("tool", sorted(TOOL_DEFINITIONS))
def test_tool_does_not_reveal_the_hidden_device(root, fhem, tool: str) -> None:
    fhem.changes = (
        "Last unsaved structural changes:\n  attr siren room x\n  define siren dummy\n  attr lamp room y"
    )
    fhem.events = [
        "2026-01-01 10:00:00 dummy siren on",
        "2026-01-01 10:00:00 Global global DEFINED siren",
        "2026-01-01 10:00:00 dummy lamp on",
    ]
    server = StdioMcpServer(
        root,
        enable_get=True,
        enable_set=True,
        active_runtime_base_url=fhem.url,
        visibility=settings(),
    )

    for arguments in TOOL_CALLS[tool]:
        if tool in BLOCKED_TOOLS:
            with pytest.raises(ValueError, match="disabled while the visibility filter"):
                server._call_tool(tool, arguments)
            continue
        if tool in {"run_live_get_http", "run_live_set_http", "set_live_attr_http", "delete_live_attr_http"}:
            with pytest.raises(ValueError, match="device not found: siren"):
                server._call_tool(tool, arguments)
            continue
        result = server._call_tool(tool, arguments)
        if tool.startswith("get_"):
            assert result.get("structuredContent", {}).get("result") is None
        assert HIDDEN not in json.dumps(result, ensure_ascii=False)

    assert not fhem.sent("get ", "set ", "attr ", "deleteattr ", "style ")


def test_filtered_results_keep_the_visible_devices(root, fhem) -> None:
    fhem.changes = "Last unsaved structural changes:\n  attr siren room x\n  attr lamp room y"
    fhem.events = [
        "2026-01-01 10:00:00 dummy siren on",
        "2026-01-01 10:00:00 dummy lamp on",
    ]
    server = make_server(root, fhem)

    assert server.list_changed_devices_http()["devices"] == ["lamp"]
    events = server.observe_live_events_http(None, duration_seconds=1)["events"]
    assert [event["device"] for event in events] == ["lamp"]
    assert {row[0] for row in server.list_live_devices_http(None)["rows"]} == {"lamp", "sensor", "Log", "global"}
    assert server.search_config("define lamp")[0]["line"] == 2
    assert server.list_config_summary()["device_count"] == 3
    validation = server.validate_config()
    assert validation == {"errors": [], "filtered": True}


def test_validate_config_reports_visible_devices_only(root) -> None:
    with (root / "fhem.cfg").open("a", encoding="utf-8") as handle:
        handle.write("define lamp dummy\ndefine siren dummy\nattr siren group Alarm\nattr siren\n")

    errors = make_server(root).validate_config()["errors"]

    assert [error["device"] for error in errors] == ["lamp"]


# --- commands ----------------------------------------------------------------


def test_commands_reach_visible_devices(root, fhem) -> None:
    server = make_server(root, fhem)

    server.run_live_get_http("lamp", "state")
    server.run_live_set_http("lamp", "on")
    server.set_live_attr_http("lamp", "comment", "x")
    server.delete_live_attr_http("lamp", "comment")

    assert fhem.sent("get ", "set ", "attr ", "deleteattr ") == [
        "get lamp state",
        "set lamp on",
        "attr ^lamp$ comment x",
        "deleteattr ^lamp$ comment",
    ]


@pytest.mark.parametrize("name", ["...", "s.ren", "nothing"])
def test_unknown_names_are_not_sent_to_fhem(root, fhem, name: str) -> None:
    server = make_server(root, fhem)

    with pytest.raises(ValueError, match="device not found"):
        server.run_live_set_http(name, "off")
    assert not fhem.sent("set ")


@pytest.mark.parametrize(
    "parameters",
    ["x [siren:state]", "x [siren:r:sec]", "x [r:siren:state:d]", "x {(Value('siren'))}"],
)
def test_set_magic_is_rejected(root, fhem, parameters: str) -> None:
    server = make_server(root, fhem)

    with pytest.raises(ValueError, match="must not contain"):
        server.run_live_set_http("lamp", parameters)
    assert not fhem.commands


# --- log switch --------------------------------------------------------------


def test_log_switch_opens_the_log_tools_only(root, fhem) -> None:
    server = make_server(root, fhem, allow_unfiltered_logs=True)

    log = server.read_live_log_http(None)
    assert "siren on" in log and "geheim" not in log
    assert server.list_live_logs_http(None)["devices"][0]["device"] == "Log"
    with pytest.raises(ValueError, match="disabled"):
        server.read_live_config_http(None)


@pytest.mark.parametrize(
    "log_path",
    ["fhem.cfg", "fhem.cfg x.log", "fhem.cfg\tx.log", "x.configDB", "fhem.cfg\n.log", " a.log"],
)
def test_log_path_cannot_reach_other_files(root, fhem, log_path: str) -> None:
    server = make_server(root, fhem, allow_unfiltered_logs=True)

    with pytest.raises(ValueError, match="log_path"):
        server.read_live_log_http(None, log_path)
    assert not fhem.commands


def test_log_answer_without_textarea_is_an_error(root, fhem) -> None:
    fhem.page = "<html>menu with all rooms</html>"
    server = make_server(root, fhem, allow_unfiltered_logs=True)

    with pytest.raises(ValueError, match="did not return"):
        server.read_live_log_http(None)


# --- bypasses ----------------------------------------------------------------


def test_rename_entry_does_not_name_a_hidden_device(root, fhem) -> None:
    fhem.devices["hall"] = fhem.devices.pop("siren") | {"attributes": {}}
    fhem.changes = "Last unsaved structural changes:\n  rename siren hall\n  attr lamp room y"

    result = make_server(root, fhem).list_changed_devices_http()

    assert result["devices"] == ["lamp"]
    assert HIDDEN not in json.dumps(result)


def test_event_filter_never_reaches_fhem_under_a_filter(root, fhem) -> None:
    fhem.events = [
        "2026-01-01 10:00:00 dummy lamp on",
        "2026-01-01 10:00:00 dummy sensor on",
    ]
    server = make_server(root, fhem, mask=False)

    events = server.observe_live_events_http(
        None, duration_seconds=1, event_monitor_filter="lamp|x;type=status"
    )["events"]

    assert fhem.informs == ["type=raw;filter=.*;fmt=JSON"]
    assert [event["device"] for event in events] == ["lamp"]


def test_chained_commands_do_not_reveal_a_hidden_device(root) -> None:
    with (root / "fhem.cfg").open("a", encoding="utf-8") as handle:
        handle.write(
            "define door dummy;define horn dummy horn-def;;x;attr horn group Alarm\n"
            "attr door room Flur;attr horn alias horn-alias\n"
        )
    server = make_server(root)

    results = [
        server.list_devices("fhem.cfg"),
        server.get_device("fhem.cfg", "door"),
        server.get_device_full("door"),
        server.list_attributes("fhem.cfg"),
        server.search_config(""),
    ]

    assert "door" in names(server)
    assert "horn" not in json.dumps(results)


def test_repeated_define_keeps_a_device_hidden(root) -> None:
    with (root / "fhem.cfg").open("a", encoding="utf-8") as handle:
        handle.write("define siren dummy\n")

    assert HIDDEN not in names(make_server(root))


def test_continued_comment_swallows_the_next_line_like_fhem(root) -> None:
    with (root / "fhem.cfg").open("a", encoding="utf-8") as handle:
        handle.write("# x \\\nattr siren room Küche\n")

    assert HIDDEN not in names(make_server(root, hidden_devices="room=Flur"))


def test_backslash_before_a_tab_does_not_continue_a_comment(root) -> None:
    with (root / "fhem.cfg").open("a", encoding="utf-8") as handle:
        handle.write("# x \\\t\nattr lamp group Alarm\n")

    assert "lamp" not in names(make_server(root))


@pytest.mark.parametrize(
    "changes",
    [
        # A further line of a hidden definition which reads like a change of "lamp".
        "  define siren notify x set a\n  attr lamp disable siren-text",
        # An unclosed "{" of a visible value swallows the hidden entry.
        "  attr lamp comment {\n  attr siren comment siren-text",
    ],
)
def test_change_details_cannot_carry_hidden_text(root, fhem, changes: str) -> None:
    fhem.changes = f"Last unsaved structural changes:\n{changes}"

    result = make_server(root, fhem).list_changed_devices_http()

    assert result["devices"] == ["lamp"]
    assert [entry["detail"] for entry in result["entries"]] == [""]


def test_change_details_stay_when_every_entry_is_visible(root, fhem) -> None:
    fhem.changes = "Last unsaved structural changes:\n  attr lamp room y\n  attr sensor alias z"

    result = make_server(root, fhem).list_changed_devices_http()

    assert [entry["detail"] for entry in result["entries"]] == ["lamp room y", "sensor alias z"]
