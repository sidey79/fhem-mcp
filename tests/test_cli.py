from pathlib import Path
from unittest.mock import patch

from fhem_mcp.__main__ import _build_parser, main

def test_get_live_device_http_cli_contract() -> None:
    args = _build_parser().parse_args(
        [
            "--config-root",
            "tests/fixtures",
            "get_live_device_http",
            "https://zeus:8088/fhem",
            "living.room-lamp",
            "--fwcsrf",
            "csrf_123",
            "--timeout-seconds",
            "2.5",
        ]
    )

    assert args.config_root == Path("tests/fixtures")
    assert args.command == "get_live_device_http"
    assert args.base_url == "https://zeus:8088/fhem"
    assert args.device_name == "living.room-lamp"
    assert args.fwcsrf == "csrf_123"
    assert args.timeout_seconds == 2.5


def test_read_live_log_http_cli_paged_contract() -> None:
    args = _build_parser().parse_args(
        [
            "--config-root",
            "tests/fixtures",
            "read_live_log_http",
            "https://zeus:8088/fhem",
            "./log/fhem.log",
            "--contains",
            "ERROR",
            "--max-lines",
            "25",
            "--response-format",
            "paged",
            "--cursor",
            "50",
            "--context-lines",
            "2",
        ]
    )

    assert args.command == "read_live_log_http"
    assert args.response_format == "paged"
    assert args.cursor == "50"
    assert args.context_lines == 2
    assert args.max_lines == 25


def test_compact_device_cli_contracts() -> None:
    parser = _build_parser()
    list_args = parser.parse_args(
        [
            "--config-root",
            "tests/fixtures",
            "list_devices",
            "fhem.cfg",
            "--format",
            "table",
            "--no-include-source",
            "--limit",
            "25",
            "--cursor",
            "25",
        ]
    )
    get_args = parser.parse_args(
        [
            "--config-root",
            "tests/fixtures",
            "get_device",
            "fhem.cfg",
            "lamp",
            "--format",
            "compact",
            "--include-source",
            "--include-raw",
        ]
    )

    assert list_args.format == "table"
    assert list_args.include_source is False
    assert list_args.limit == 25
    assert list_args.cursor == "25"
    assert get_args.format == "compact"
    assert get_args.include_source is True
    assert get_args.include_raw is True


def test_compact_device_cli_forwards_output_options() -> None:
    with patch("sys.argv", [
        "fhem-mcp",
        "--config-root",
        "tests/fixtures",
        "list_devices",
        "fhem.cfg",
        "--format",
        "table",
        "--no-include-source",
        "--limit",
        "25",
        "--cursor",
        "25",
    ]), patch("fhem_mcp.__main__.FhemMcpServer") as server_class:
        server_class.return_value.list_devices.return_value = {}
        main()

    server_class.return_value.list_devices.assert_called_once_with(
        "fhem.cfg", "table", False, 25, "25",
        name_contains=None, room=None, type=None, generic_device_type=None,
    )

    with patch("sys.argv", [
        "fhem-mcp",
        "--config-root",
        "tests/fixtures",
        "get_device",
        "fhem.cfg",
        "lamp",
        "--format",
        "compact",
        "--include-source",
        "--include-raw",
    ]), patch("fhem_mcp.__main__.FhemMcpServer") as server_class:
        server_class.return_value.get_device.return_value = {}
        main()

    server_class.return_value.get_device.assert_called_once_with(
        "fhem.cfg", "lamp", "compact", True, True
    )


def test_live_get_and_set_cli_enable_switches() -> None:
    parser = _build_parser()
    get_args = parser.parse_args([
        "--config-root", "tests/fixtures", "--enable-get",
        "--active-runtime-base-url", "https://zeus:8088/fhem",
        "run_live_get_http", "Weather", "forecast tomorrow",
    ])
    set_args = parser.parse_args([
        "--config-root", "tests/fixtures", "--enable-set",
        "--active-runtime-base-url", "https://zeus:8088/fhem",
        "run_live_set_http", "lamp", "on",
    ])
    defaults = parser.parse_args([
        "--config-root", "tests/fixtures", "list_config_files",
    ])
    assert get_args.enable_get is True and get_args.enable_set is False
    assert get_args.active_runtime_base_url == "https://zeus:8088/fhem"
    assert get_args.get_parameters == "forecast tomorrow"
    assert set_args.enable_set is True and set_args.enable_get is False
    assert set_args.set_parameters == "on"
    assert defaults.enable_get is False and defaults.enable_set is False


def test_live_attr_cli_arguments() -> None:
    parser = _build_parser()
    set_args = parser.parse_args([
        "--config-root", "tests/fixtures", "--enable-set",
        "--active-runtime-base-url", "https://zeus:8088/fhem",
        "set_live_attr_http", "lamp", "room", "Living Room",
    ])
    del_args = parser.parse_args([
        "--config-root", "tests/fixtures", "--enable-set",
        "--active-runtime-base-url", "https://zeus:8088/fhem",
        "delete_live_attr_http", "lamp", "room",
    ])
    assert (set_args.device_name, set_args.attribute_name, set_args.value) == ("lamp", "room", "Living Room")
    assert (del_args.device_name, del_args.attribute_name) == ("lamp", "room")


def test_live_attr_cli_dispatch_argument_order() -> None:
    common = ["--config-root", "tests/fixtures", "--enable-set",
              "--active-runtime-base-url", "https://zeus:8088/fhem"]
    options = ["--fwcsrf", "tok", "--timeout-seconds", "2.5", "--username", "u",
               "--password", "p", "--ca-file", "/ca.pem", "--ca-path", "/cas"]
    with patch("sys.argv", ["fhem-mcp", *common, "set_live_attr_http", "lamp", "room",
                            "Living Room", *options]), \
            patch("fhem_mcp.__main__.FhemMcpServer") as server_class:
        server_class.return_value.set_live_attr_http.return_value = {}
        main()
    server_class.return_value.set_live_attr_http.assert_called_once_with(
        "lamp", "room", "Living Room", "tok", 2.5, "u", "p", "/ca.pem", "/cas"
    )
    with patch("sys.argv", ["fhem-mcp", *common, "delete_live_attr_http", "lamp", "room",
                            *options]), \
            patch("fhem_mcp.__main__.FhemMcpServer") as server_class:
        server_class.return_value.delete_live_attr_http.return_value = {}
        main()
    server_class.return_value.delete_live_attr_http.assert_called_once_with(
        "lamp", "room", "tok", 2.5, "u", "p", "/ca.pem", "/cas"
    )


def test_list_changed_devices_cli_takes_no_device_argument() -> None:
    parser = _build_parser()
    args = parser.parse_args([
        "--config-root", "tests/fixtures", "--enable-get",
        "--active-runtime-base-url", "https://zeus:8088/fhem",
        "list_changed_devices_http", "--fwcsrf", "tok",
    ])
    assert args.command == "list_changed_devices_http"
    assert args.enable_get is True
    assert args.fwcsrf == "tok"


def test_device_search_cli_forwards_filters() -> None:
    filters = [
        "--name-contains", "licht", "--room", "Kitchen",
        "--type", "dummy", "--generic-device-type", "light",
    ]
    expected = {
        "name_contains": "licht", "room": "Kitchen",
        "type": "dummy", "generic_device_type": "light",
    }
    for command, target in (("list_devices", "fhem.cfg"), ("list_live_devices_http", "http://x/fhem")):
        with patch("sys.argv", [
            "fhem-mcp", "--config-root", "tests/fixtures", command, target, *filters,
        ]), patch("fhem_mcp.__main__.FhemMcpServer") as server_class:
            method = getattr(server_class.return_value, command)
            method.return_value = {}
            main()
        assert method.call_args.args[0] == target
        assert expected.items() <= method.call_args.kwargs.items()
