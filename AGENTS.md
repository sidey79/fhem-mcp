# Agent instructions

Build a FHEM MCP server.

Core principle:
Do not try to fully reimplement FHEM's parser. FHEM's config parsing is coupled with applying commands and creating Perl runtime structures. Treat static config parsing as best-effort only.

Architecture:
- Source View: reads fhem.cfg and include files for source mapping, diffs, patches and review.
- Runtime View: queries a running FHEM instance for the authoritative active model.
- Sandbox Validation: validates risky changes in an isolated FHEM test instance.

Phase 1 scope:
- read-only config access
- parse define, attr, include comments and source locations
- expose devices and attributes through MCP tools
- read-only runtime access via jsonlist2 or HTTP/Telnet
- propose patches as diffs
- validate patches
- no automatic production apply

Phase 2 active runtime scope (explicit opt-in extension):
- device-specific GET over HTTP, enabled only with the global `--enable-get` switch
- device-specific SET over HTTP, enabled only with the independent global `--enable-set` switch
- both active command families are disabled by default
- enabling either command family requires one operator-approved `active_runtime_base_url` fixed at server startup
- MCP callers cannot select or override the active-runtime endpoint
- active-runtime CSRF and command requests must reject HTTP redirects
- FHEM `allowed` is the authoritative device/command authorization layer after enablement
- only literal device names and validated device-specific parameters are accepted
- attribute set/change/delete over HTTP (`set_live_attr_http`, `delete_live_attr_http`) is part of the SET command family and enabled by `--enable-set` (no separate switch)
- only literal device and attribute names and validated values are accepted; the server builds only `attr <device> <name> <value>` and `deleteattr <device> <name>`
- no arbitrary FHEM command execution, `devspec`, `delete`, `shutdown`, `rereadcfg`, `define`, or free `attr` pass-through

Safety:
- no uncontrolled shell execution
- no direct set/delete/shutdown/rereadcfg in phase 1
- all Phase 1 configuration changes must be proposed as patches
- every proposed patch must be reversible
- Phase 2 SET changes runtime state only after explicit `--enable-set`; authorization remains in FHEM `allowed`
- production FHEM must not be modified by tests
- every output path masks secrets by default (`src/fhem_mcp/masking.py`); new tools must mask before they filter or search, and add a leak test
- every tool that returns or addresses devices applies the operator's visibility filter (`src/fhem_mcp/visibility.py`); a new tool needs an entry in `TOOL_CALLS` in `tests/test_visibility.py`
- the devspec of the visibility filter is operator configuration and is evaluated locally; it is never taken from a caller and never sent to FHEM

Preferred stack:
- Python
- pytest
- typed data models
- clear adapter interfaces

Versioning policy:
- Use Semantic Versioning (SemVer): `MAJOR.MINOR.PATCH`.
- The version source of truth for minor and major versions is `pyproject.toml` in `[project].version`.
- Patch releases are numbered by the release workflow from the last `vX.Y.Z` tag.
- Change the version with `python scripts/set_version.py X.Y.Z`, which updates every file that names it.

SemVer bump rules:
- `PATCH`: bug fixes, refactoring without behavior change, docs-only runtime-neutral updates.
- `MINOR`: backward-compatible new features, new MCP tools, additive APIs.
- `MAJOR`: breaking changes in APIs, tool contracts, behavior, or required configuration.

Branch and PR rules:
- A PR with `MINOR` or `MAJOR` scope must raise the version before merge.
- A PR with `PATCH` scope does not change the version.
- If uncertain between two bump levels, choose the higher one.
- Do not reuse an already released version.

Release rules:
- Only `.github/workflows/release.yml` publishes images. Pushes and pull requests test and build without publishing.
- A weekly run cuts a patch release if image-relevant files (`Dockerfile`, `.dockerignore`, `pyproject.toml`, `src/`) changed since the last release. It never releases a minor or major version on its own.
- The first release and every minor or major release are started by hand: run the `release` workflow with mode `version`, or publish a GitHub release whose tag `vX.Y.Z` matches `pyproject.toml`.
- Docker image tags align with the release version. A published version tag is never overwritten.
- A release that failed after the image push is finished by the next run, from the commit recorded in the image.
- `latest` is mutable and only moves to the newest release after successful CI, never to a pre-release.
