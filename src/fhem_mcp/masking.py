"""Best-effort masking of secrets in FHEM data before it reaches a client.

Secrets are recognised by the name of a reading, attribute or key and by a few
text patterns. This is not a security boundary: a password without a telling name
(for example a positional argument in a DEF) is not detected.
"""

from __future__ import annotations

from functools import lru_cache
import re


MASK = "***"

# Matched anywhere in a name, after removing the separators ("api_key" -> "apikey").
_SECRET_PARTS = (
    "password",
    "passwort",
    "kennwort",
    "passwd",
    "passphrase",
    "token",
    "secret",
    "apikey",
    "aeskey",
    "hmkey",
    "credential",
    "privatekey",
)
# Too common inside harmless words ("ping", "author", "bypass"): whole words only.
_SECRET_WORDS = frozenset(
    {
        "pass", "pwd", "pw", "userpw", "userpass", "mqttpass", "mqttpw", "pin", "userpin",
        "pincode", "auth", "authorization", "authkey", "cookie", "psk",
    }
)

_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_NAME_SEPARATOR = re.compile(r"[^A-Za-z0-9]+")

# Anchored at "://": scanning for a scheme would be quadratic on long words.
# First form: "@" inside the authority. Second: a password containing "/", where
# "host:8083/path@x" must not count. The lengths are bounded, otherwise a long line
# with many "://" takes quadratic time.
_URL_CREDENTIALS = re.compile(
    r"(://)(?:([^/\s\"']{0,2048})@|([^/\s\"'@:]{0,256}:(?!\d+(?:[/?#]|$))[^\s\"'?#]{0,256})@)"
)
# Schemes and cookie lists are free form: everything up to the closing quote is secret.
_HEADER = re.compile(
    r"(\b(?:authorization|cookie)[\"']?[ \t]*(?:=>|[:=])[ \t]*)"
    r"(?:([\"'])((?:(?!\2).)+)|([^\"'\s].*))",
    re.IGNORECASE,
)
_BEARER = re.compile(r"(\bbearer\s+)[A-Za-z0-9._~+/=-]{16,}", re.IGNORECASE)
# Only the key and separator are matched, so a harmless key never swallows the next one.
_KEY = re.compile(r"(?<![A-Za-z0-9_.-])([A-Za-z0-9_.-]+)[\"']?[ \t]*(?:=>|=|:(?!//))[ \t]*")
_QUOTED = {quote: re.compile(rf"{quote}(?:\\.|[^{quote}\\])*{quote}") for quote in "\"'"}
_QUERY_VALUE = re.compile(r"[^\s&#\"']*")
# FHEMWEB widget specs such as "password:textField" (userattr, setList) are not values.
_WIDGET = re.compile(r"(?:textField(?:NL|-long)?|noArg|slider,[\d.,-]+)(?![^\s,])")

# FHEM commands, also as logged or emitted by "global" (e.g. "ATTR dev name value").
# A lookahead, so that "set by attr dev password x" still finds the inner command.
_COMMAND = re.compile(
    r"\b(?=(?P<full>(?P<command>attr|setreading|set)[ \t]+(?:-\S+[ \t]+)*\S+[ \t]+"
    r"(?P<name>[^\s;\"']+)(?:[ \t]+|$)))",
    re.IGNORECASE,
)
_SETSTATE = re.compile(
    r"\bsetstate[ \t]+\S+[ \t]+\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?[ \t]+"
    r"(?P<name>\S+)[ \t]+",
    re.IGNORECASE,
)
_FILELOG = re.compile(r"^\d{4}-\d\d-\d\d_\d\d:\d\d:\d\d(?:\.\d+)?[ \t]+\S+[ \t]+(?P<name>[^\s:]+):[ \t]+")


def is_hidden_name(name: str) -> bool:
    """FHEM hides readings and internals whose name starts with a dot."""
    return name.startswith(".")


@lru_cache(maxsize=4096)
def is_secret_name(name: str) -> bool:
    words = [
        word.lower()
        for part in _NAME_SEPARATOR.split(name)
        for word in _CAMEL_BOUNDARY.split(part)
        if word
    ]
    joined = _NAME_SEPARATOR.sub("", name).lower()
    if any(part in joined for part in _SECRET_PARTS):
        return True
    return any(word.rstrip("0123456789") in _SECRET_WORDS for word in words)


def _replace_credentials(match: re.Match[str]) -> str:
    userinfo = match.group(2) if match.group(2) is not None else match.group(3)
    masked = f"{MASK}:{MASK}" if ":" in userinfo else MASK
    return f"{match.group(1)}{masked}@"


def mask_url_credentials(text: str) -> str:
    return _URL_CREDENTIALS.sub(_replace_credentials, text)


def _replace_header(match: re.Match[str]) -> str:
    return match.group(1) + (match.group(2) or "") + MASK


def _is_command_secret(match: re.Match[str]) -> bool:
    name = match.group("name")
    hidden = match.group("command").lower() == "setreading" and is_hidden_name(name)
    return hidden or is_secret_name(name)


def _is_reading_secret(match: re.Match[str]) -> bool:
    name = match.group("name")
    return is_hidden_name(name) or is_secret_name(name.rstrip(":"))


def _leading_secret_start(line: str) -> int | None:
    """Where the value starts if the line itself is a secret command or reading."""
    indent = len(line) - len(line.lstrip())
    command = _COMMAND.match(line, indent)
    if command is not None and _is_command_secret(command):
        return command.end("full")
    for pattern in (_SETSTATE, _FILELOG):
        reading = pattern.match(line, indent)
        if reading is not None and _is_reading_secret(reading):
            return reading.end()
    return None


def _embedded_secret_starts(line: str) -> list[int]:
    """Like above, for commands quoted inside log lines or Perl code."""
    starts = [m.end("full") for m in _COMMAND.finditer(line) if _is_command_secret(m)]
    for pattern in (_SETSTATE, _FILELOG):
        starts.extend(m.end() for m in pattern.finditer(line) if _is_reading_secret(m))
    return starts


def _is_unfinished(rest: str) -> bool:
    """Whether the text after a key or closing quote goes on in the next line."""
    code = rest
    for quoted in _QUOTED.values():
        code = quoted.sub("", code)
    code = code.partition("#")[0].rstrip()
    opened = sum(map(code.count, "([{")) - sum(map(code.count, ")]}"))
    return rest.startswith("#") or code.endswith(".") or opened > 0


def _open_quote(line: str, end: int) -> int | None:
    """Position of a quote opened before ``end`` and not closed until there."""
    for quote in "\"'":
        before = line[:end]
        if before.count(quote) % 2 == 0:
            continue
        opening = before.rfind(quote)
        # An apostrophe in "it's" does not open a string.
        if quote == "'" and opening and before[opening - 1].isalpha():
            continue
        return opening
    return None


def _is_command_closed(line: str, start: int) -> bool:
    """Whether the secret command starting its value at ``start`` ends on this line."""
    opening = _open_quote(line, start)
    if opening is None:
        return line.endswith(";")
    # Skips escaped quotes, which do not close the string.
    quoted = _QUOTED[line[opening]].match(line, opening)
    if quoted is None or quoted.end() - 1 <= start:
        return False
    return not _is_unfinished(line[quoted.end() :])


def _bare_value_end(line: str, key_start: int, start: int) -> int:
    """An unquoted value runs to the end of the line unless something delimits it."""
    if key_start and line[key_start - 1] in "?&":
        query = _QUERY_VALUE.match(line, start)
        assert query is not None
        return query.end()
    opening = _open_quote(line, key_start)
    if opening is not None:
        closing = line.find(line[opening], start)
        if closing >= 0:
            return closing
    return len(line)


def _mask_key_values(line: str) -> tuple[str, bool]:
    """Mask "name=value" patterns; the flag is set if the value is left open."""
    pieces: list[str] = []
    done = 0
    open_value = False
    first_start = last_start = None
    for key in _KEY.finditer(line):
        if key.start() < done or not is_secret_name(key.group(1)):
            continue
        start = key.end()
        if start >= len(line):
            open_value = True
            continue
        first_start = start if first_start is None else first_start
        last_start = start
        open_value = open_value or line[start] == "#"
        quote = line[start]
        if quote in _QUOTED:
            quoted = _QUOTED[quote].match(line, start)
            start += 1
            if quoted is None:
                end, open_value = len(line), True
            else:
                end = quoted.end() - 1
        elif key.group(0).endswith(":") and _WIDGET.match(line, start):
            continue
        else:
            end = _bare_value_end(line, key.start(), start)
        if end <= start:
            continue
        pieces.append(line[done:start])
        pieces.append(MASK)
        done = end
    # Only the outermost keys: checking the rest of the line for each one is quadratic.
    if first_start is not None and not open_value:
        open_value = _is_unfinished(line[first_start:]) or _is_unfinished(line[last_start:])
    pieces.append(line[done:])
    return "".join(pieces), open_value


def _mask_line(line: str) -> tuple[str, bool]:
    """Mask one line; the flag tells whether the next, continued line is secret."""
    continues = line.rstrip().endswith("\\")
    # All of them: a value's own trailing "\" precedes the continuation marker.
    core = line.rstrip().rstrip("\\").rstrip() if continues else line
    suffix = line[len(core) :]
    secret = False
    starts = _embedded_secret_starts(line)
    if starts:
        secret = not all(_is_command_closed(core, start) for start in starts)
        if min(starts) < len(core):
            core = core[: min(starts)] + MASK
    core = mask_url_credentials(core)
    core = _HEADER.sub(_replace_header, core)
    core = _BEARER.sub(rf"\g<1>{MASK}", core)
    core, open_value = _mask_key_values(core)
    return core + suffix, continues and (secret or open_value)


def _mask_logical_line(lines: list[str]) -> list[str]:
    """Mask the physical lines of one "\\"-continued FHEM line."""
    pieces: list[tuple[int, int, int]] = []  # start and end in logical line, indent
    parts: list[str] = []
    position = 0
    for index, line in enumerate(lines):
        piece = line.rstrip()
        if piece.endswith("\\"):
            piece = piece[:-1].rstrip()
        indent = len(piece) - len(piece.lstrip()) if index else 0
        piece = piece[indent:]
        pieces.append((position, position + len(piece), indent))
        parts.append(piece)
        position += len(piece) + 1
    secret_start = _leading_secret_start(" ".join(parts))

    out: list[str] = []
    continued = False
    for index, (line, (start, end, indent)) in enumerate(zip(lines, pieces)):
        suffix = " \\" if line.rstrip().endswith("\\") else ""
        if continued or (secret_start is not None and start >= secret_start):
            out.append(MASK + suffix)
            continued = continued and bool(suffix)
        elif secret_start is not None and end > secret_start:
            out.append(_mask_line(line[: indent + secret_start - start])[0] + MASK + suffix)
        else:
            masked, continued = _mask_line(line)
            # Perl code may put the concatenation operator at the start of the next line.
            following = parts[index + 1] if index + 1 < len(parts) else ""
            continued = continued or (masked != line and following.startswith("."))
            out.append(masked)
    return out


def mask_text(content: str) -> str:
    """Mask a config, log or response line by line, keeping every line ending."""
    out: list[str] = []
    lines: list[str] = []
    endings: list[str] = []
    physical = content.splitlines(keepends=True)
    for number, line in enumerate(physical, start=1):
        body = line.rstrip("\r\n")
        lines.append(body)
        endings.append(line[len(body) :])
        # Like the parser: a comment line is never continued.
        continues = body.rstrip().endswith("\\") and not lines[0].lstrip().startswith("#")
        if continues and number < len(physical):
            continue
        out.extend(map(str.__add__, _mask_logical_line(lines), endings))
        lines, endings = [], []
    return "".join(out)


def _mask_lines(value: str) -> str:
    """Mask a multi-line value like the "\\"-continued config line it is saved as.

    A secret may start on one line and end on a later one.
    """
    lines = value.split("\n")
    masked = _mask_logical_line([f"{line}\\" for line in lines[:-1]] + lines[-1:])
    for index, line in enumerate(masked[:-1]):
        line = line[:-1]  # the continuation marker added above
        masked[index] = line[:-1] if line.endswith(f"{MASK} ") else line
    return "\n".join(masked)


def leaves_secret_open(text: str) -> bool:
    """Whether a secret started in ``text`` may go on in a following line."""
    lines = [line for line in text.split("\n") if line.strip()]
    if not lines:
        return False
    last = lines[-1].rstrip(" \\")
    if _mask_key_values(last)[1]:
        return True
    # A quoted secret command that does not end here, e.g. in a wrongly split change.
    if any(
        _open_quote(last, start) is not None and not _is_command_closed(last, start)
        for start in _embedded_secret_starts(last)
    ):
        return True
    return "\n" in text and _mask_lines(f"{text}\nx").endswith(f"\n{MASK}")


def mask_value(name: str, value: str | None) -> str | None:
    """Mask the value of a named reading, attribute or internal."""
    if value is None:
        return None
    if is_secret_name(name):
        return MASK
    return _mask_lines(value) if "\n" in value else mask_text(value)
