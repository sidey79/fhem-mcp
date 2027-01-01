# FHEM MCP Server Specification

## Goal
Expose FHEM configuration and runtime state safely to AI agents through MCP.

## Key constraint
FHEM's parser is integrated in fhem.pl and applies the configuration while parsing. Therefore, this project must not attempt to use the production parser directly for static analysis.

## Architecture
Source View + Runtime View + Sandbox Validation.

## Implemented tools
- list_config_files
- read_config_file
- read_live_config_http(base_url?, config_path?, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)
- read_live_log_http(base_url?, log_path?, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?, contains?, regex?, since?, until?, max_lines?, ignore_case?, response_format?, cursor?, context_lines?)
- list_live_logs_http(base_url?, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)
- observe_live_events_http(base_url?, duration_seconds?, event_monitor_filter? raw regex / TYPE=<type>, device_regex?, event_regex?, max_events?, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)
- get_live_device_http(base_url?, device_name, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)
- run_live_get_http(device_name, get_parameters, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)
- run_live_set_http(device_name, set_parameters, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)
- set_live_attr_http(device_name, attribute_name, value, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)
- delete_live_attr_http(device_name, attribute_name, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)
- list_changed_devices_http(fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)
- list_live_devices_http(base_url?, name_contains?, room?, type?, generic_device_type?, limit?, cursor?, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)
- list_devices(relative_path, format?, include_source?, limit?, cursor?, name_contains?, room?, type?, generic_device_type?)
- get_device
- list_groups(relative_path?, group_name?)
- list_rooms(relative_path?)
- list_attributes(relative_path, device_name?)
- find_devices_by_attr(relative_path, attribute, value?)
- find_devices_by_type(relative_path, device_type)
- list_includes(relative_path)
- list_config_summary(relative_path?)
- search_config(pattern, relative_path?)
- validate_config(relative_path?)
- get_device_full(device_name)

### Runtime View contract
`get_live_device_http` runs the read-only FHEM command `jsonlist2 <device_name>` for one literal, conservatively validated device name. It does not accept arbitrary `devspec` expressions, field selections, or FHEM commands.

`list_live_devices_http` takes no device or command input. It sends only the constant `jsonlist2 .* TYPE alias room genericDeviceType` and applies its filters locally on masked data; filter values never reach FHEM. It returns a table with `name`, `type`, `alias`, `room` and `genericDeviceType`, sorted by name, with 1 to 500 rows per page (default 100). Devices hidden by `allowed` or by the `ignore` attribute are missing.

`list_devices` and `list_live_devices_http` share these case-insensitive filters, combined with AND: `name_contains` (substring of name or alias), `room` (one complete entry of the comma-separated attribute), `type` and `generic_device_type` (complete value). Blank filters are errors.

For MCP calls, all read-only HTTP tools use `active_runtime_base_url` when `base_url` is omitted. An explicit `base_url` overrides that default. Active Phase 2 GET/SET tools never expose an endpoint override.

An unknown device returns `null`. A matching device returns this normalized shape:

```json
{
  "name": "lamp",
  "internals": {"TYPE": "dummy"},
  "attributes": {"room": "Living"},
  "readings": {
    "state": {"value": "on", "time": "2026-07-15 12:00:00"}
  },
  "possible_sets": "off on",
  "possible_attributes": "room alias"
}
```

Malformed JSON, a missing `Results` member, a structurally invalid result, or more than one exact match is an error. The tool is read-only and must never issue `set`, `delete`, `shutdown`, `rereadcfg`, or another modifying command.

`run_live_get_http` and `run_live_set_http` are Phase 2 active runtime access. This is an intentional extension beyond the unchanged Phase 1 read-only scope and requires explicit operator enablement. They are disabled by default and enabled independently at server startup with `--enable-get` and `--enable-set`. Enabling either requires an operator-approved `--active-runtime-base-url`; startup fails without it, and active tool schemas do not expose `base_url`. The server constructs only `get <literal-device> <validated-parameters>` or `set <literal-device> <validated-parameters>` and sends it URL-encoded with `XHR=1` and optional `fwcsrf`. Empty parameters, `devspec` device expressions, semicolons, NUL, line breaks, tabs, and other control characters are rejected before network access. `list_changed_devices_http` takes no device or command input: it sends only the constant `save ?`, which lists FHEM's unsaved structural changes without saving them or evaluating Perl. FHEM stores only the parameter text of each change, so the device name is reported only for `attr`, `deleteAttr`, `delete` and `rename`; `define`, `modify` and other entries have `device: null`. The list is limited by FHEM's `maxChangeLog` attribute (default 10) and long parameters are truncated by FHEM. A multi-line value stays in one entry and keeps its line breaks in `detail`; this is best effort, because FHEM does not delimit entries (outside an unclosed `{`, a continuation line that starts with two spaces and a change command such as `set` is read as a new entry; an unmatched `{` in a value can merge the following entry into it). If a change ends with an unfinished secret, all following entries are returned as `***` without a device.

`set_live_attr_http` and `delete_live_attr_http` belong to the SET family and are enabled by `--enable-set` (no separate switch). The server constructs only `attr ^<device>$ <literal-attribute> <validated-value>` or `deleteattr ^<device>$ <literal-attribute>`. FHEM reads the first argument as a devspec, so the literal device name is sent as an anchored, escaped regex (`.` becomes `\\.`): it matches exactly that device, can never match several, and a name such as `-a` cannot be read as a flag. Attribute names must match `[A-Za-z0-9_.:-]+`; values must be non-empty. They may span several lines (with or without Perl code): line feed and tab are allowed, `\r\n` is stored as `\n`, every other control character is rejected. The value is the text as FHEMWEB's editor shows it, without trailing `\` continuation markers. Semicolons are written once (e.g. Perl code) and are doubled to `;;` before sending, so FHEM keeps them as part of the value instead of splitting the command line. Before the change the current value is read best effort with `jsonlist2 <device>`; this needs read permission in FHEM `allowed` in addition to the write permission (without it the change still runs and `previous_state` is `unknown`). The result carries `previous_state` (`set`: `previous_value` holds the old value; `unset`: the device exists and the attribute was not set; `unknown`: could not be read, so do not roll back by deleting) and `previous_value`.

Authorization is delegated to FHEM after global enablement. The active-runtime endpoint is immutable for the server lifetime and cannot be selected or overridden by MCP callers. Active CSRF-token and command requests reject every HTTP redirect so credentials and mutations cannot leave the approved endpoint. Deployments should use a dedicated FHEMWEB `apiWeb` instance protected by `allowed`, narrow `allowfrom`, HTTPS, authentication, and CSRF. The MCP server intentionally does not duplicate device- or option-level policy.

GET results and SET results contain the literal device name, first option, trimmed parameters, and unchanged FHEM response text. Module errors remain response text because generic success/error interpretation is not reliable. Connection, TLS, validation, and disabled-feature failures are tool errors. GET handlers can block or have side effects; SET explicitly changes runtime state. No arbitrary FHEM command, `delete`, `shutdown`, `rereadcfg`, `define`, or free `attr` pass-through is exposed; the only attribute commands are the two fixed forms constructed by `set_live_attr_http` and `delete_live_attr_http`.

## Device visibility filter

The operator may restrict the visible devices with `--visible-devices` and `--hidden-devices` (or `FHEM_MCP_VISIBLE_DEVICES`, `FHEM_MCP_HIDDEN_DEVICES`). There is no tool argument for it, and without these options nothing changes.

- The devspec subset (`NAME`, `TYPE`, `room`, `group`, `,`, `:FILTER=`) is evaluated by this server. Anything else is a startup error. Caller input is never used as a devspec.
- A device is visible if it passes in every view that knows it: the include tree of `--visibility-config` (default `fhem.cfg`) and, if available, the constant `jsonlist2 .* TYPE room group`.
- Hidden devices behave as non-existent. GET, SET and attribute commands are only sent for a loaded, visible device; SET rejects `[device:reading]` and `{(...)}`.
- Raw config tools are blocked. Log tools are blocked unless `--allow-unfiltered-logs` is set, and then are not filtered; `log_path` must be a `.log` path without whitespace.
- `list_changed_devices_http` returns an empty `detail` for all entries if any entry was dropped or an entry may have absorbed another one, because `save ?` does not delimit entries.
- The config view reads lines as FHEM does, including `;` chains and continued comment lines.
- `validate_config` marks its result with `"filtered": true`.
- The filter is not a replacement for FHEM `allowed`. The limits and the per-tool behaviour are listed in the README.

## Secret masking

Masking is on by default for every MCP and CLI output; only the operator can disable it with `--no-mask-secrets`. There is no tool argument for it.

- Values of secret-named readings, attributes, internals and keys, URL credentials and `Authorization` headers are replaced by `***`. Hidden (dot-prefixed) readings and internals are omitted from live devices and events.
- Data is masked before it is filtered, searched or paged, including log cursors. `event_monitor_filter` is evaluated by this server on masked data; FHEM receives `.*`.
- A GET or SET that names a secret returns `***` as its whole response. SET and attribute input with `***` in place of a secret is rejected.
- Detection is name and pattern based and best effort. It is not an authorization or confidentiality boundary.

With masking enabled, "unchanged" or "original" text in the contracts above means unchanged apart from masked secrets.

## Future tools
- Broader Runtime View queries (Telnet adapters, arbitrary searches, and extended live tools)
- get_device_state
- get_readings
- find_references
- propose_patch
- preview_patch
- validate_patch
- any write/apply workflows

## Out of scope
- full FHEM-compatible parser
- automatic production configuration writes
- uncontrolled live set commands
- direct production rereadcfg
