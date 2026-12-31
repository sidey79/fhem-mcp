# CLI und MCP Access

Diese Seite bündelt den operativen Zugriff über CLI und MCP-stdio.

## CLI Nutzung

```bash
# Config-Dateien auflisten
fhem-mcp --config-root tests/fixtures list_config_files

# Konfigdatei lesen
fhem-mcp --config-root tests/fixtures read_config_file fhem.cfg

# Geräte aus einer Datei auflisten
fhem-mcp --config-root tests/fixtures list_devices fhem.cfg

# Geräte in der Config suchen
fhem-mcp --config-root tests/fixtures list_devices fhem.cfg --format table --name-contains lamp

# Geräte in der laufenden FHEM-Instanz suchen
fhem-mcp --config-root tests/fixtures list_live_devices_http http://fhem.example:8083/fhem --name-contains licht --room Wohnzimmer

# Gerätedetails lesen
fhem-mcp --config-root tests/fixtures get_device fhem.cfg lamp

# Neue Phase-1 Tools
fhem-mcp --config-root tests/fixtures list_groups fhem.cfg
fhem-mcp --config-root tests/fixtures list_rooms fhem.cfg
fhem-mcp --config-root tests/fixtures list_attributes fhem.cfg tempSensor
fhem-mcp --config-root tests/fixtures find_devices_by_attr fhem.cfg room Sensors
fhem-mcp --config-root tests/fixtures find_devices_by_type fhem.cfg MQTT2_DEVICE
fhem-mcp --config-root tests/fixtures list_includes fhem.cfg
fhem-mcp --config-root tests/fixtures list_config_summary fhem.cfg
fhem-mcp --config-root tests/fixtures search_config "attr tempSensor room" fhem.cfg
fhem-mcp --config-root tests/fixtures validate_config fhem.cfg
fhem-mcp --config-root tests/fixtures get_device_full tempSensor

# Autoritativen Runtime-Snapshot eines einzelnen Geräts lesen
fhem-mcp --config-root tests/fixtures get_live_device_http http://fhem.example:8083/fhem lamp

# Aktives GET global einschalten
fhem-mcp --config-root tests/fixtures --enable-get --active-runtime-base-url http://fhem.example:8083/fhem run_live_get_http Weather "forecast tomorrow"

# Aktives SET unabhängig davon global einschalten
fhem-mcp --config-root tests/fixtures --enable-set --active-runtime-base-url http://fhem.example:8083/fhem run_live_set_http lamp "on"

# Attribut setzen/ändern und entfernen (ebenfalls über --enable-set)
fhem-mcp --config-root tests/fixtures --enable-set --active-runtime-base-url http://fhem.example:8083/fhem set_live_attr_http lamp room "Living Room"
fhem-mcp --config-root tests/fixtures --enable-set --active-runtime-base-url http://fhem.example:8083/fhem delete_live_attr_http lamp room

# Ungespeicherte FHEM-Strukturänderungen und betroffene Geräte lesen (benötigt --enable-get)
fhem-mcp --config-root tests/fixtures --enable-get --active-runtime-base-url http://fhem.example:8083/fhem list_changed_devices_http
```

Alternativ über Python-Modul:

```bash
python -m fhem_mcp --config-root tests/fixtures list_config_files
```

## Sichtbarkeitsfilter

```bash
fhem-mcp --config-root /ABSOLUTER/PFAD/ZU/DEINEN/FHEM/CONFIGS \
  --hidden-devices 'group=Alarm,WEB.*' \
  list_devices fhem.cfg
```

Die Optionen gelten für die CLI und für `mcp-stdio`. Details: [README](../README.md#sichtbarkeitsfilter-für-geräte).

## MCP stdio Entry-Point

```bash
python -m fhem_mcp --config-root /ABSOLUTER/PFAD/ZU/DEINEN/FHEM/CONFIGS mcp-stdio
```

Unterstützte MCP-Methoden:

- `initialize`
- `tools/list`
- `tools/call` für die Phase-1 Source- und Runtime-View-Tools

Der Runtime-Aufruf ist auch per MCP als `get_live_device_http` mit diesem Vertrag verfügbar:

```json
{
  "base_url": "http://fhem.example:8083/fhem",
  "device_name": "lamp",
  "timeout_seconds": 10,
  "username": "optional",
  "password": "optional",
  "fwcsrf": "optional",
  "ca_file": "optional",
  "ca_path": "optional"
}
```

Die Antwort ist `null`, wenn das exakte Gerät nicht existiert. Andernfalls enthält sie `name`, die Objekte `internals` und `attributes`, ein `readings`-Objekt mit `value` und `time` je Reading sowie `possible_sets` und `possible_attributes` als String oder `null`. Es wird ausschließlich `jsonlist2 <device_name>` ausgeführt; freie `devspec`-Ausdrücke, Telnet und schreibende FHEM-Befehle sind nicht Teil dieses Tools.

`run_live_get_http` und `run_live_set_http` sind davon getrennte aktive Phase-2-Runtime-Aufrufe. Sie sind eine bewusst aufgenommene Erweiterung außerhalb des unveränderten Phase-1-Read-only-Scopes. Sie sind standardmäßig deaktiviert und werden unabhängig mit den globalen Schaltern `--enable-get` und `--enable-set` freigeschaltet. Sobald einer aktiv ist, ist zusätzlich der globale Startparameter `--active-runtime-base-url` erforderlich. Die Schalter gelten auch beim Start von `mcp-stdio`. Beide Tools akzeptieren nur einen literalen Gerätenamen und lehnen leere Parameter, Semikolon, NUL, Newline, Tab und andere Steuerzeichen vor einem Netzwerkzugriff ab. Die unveränderte FHEM-Antwort steht in `response`. Das Tool `list_changed_devices_http` ist ein Read-only-Aufruf über `--enable-get`; es nimmt keine Eingaben außer Verbindungsoptionen entgegen, sendet fest `save ?` und liefert `entries` (je Eintrag `command`, `device` oder `null`, `detail`) sowie `devices`. Den Gerätenamen liefert FHEM nur für `attr`, `deleteAttr`, `delete` und `rename`; bei `define` und `modify` ist `device` `null`. Die Liste ist durch das FHEM-Attribut `maxChangeLog` begrenzt (Standard 10).

`set_live_attr_http` und `delete_live_attr_http` gehören zur SET-Familie und werden mit `--enable-set` freigeschaltet; es gibt keinen eigenen Schalter. Sie erzeugen ausschließlich `attr <device> <name> <value>` beziehungsweise `deleteattr <device> <name>`. Gerät und Attributname müssen literal sein (`[A-Za-z0-9_.:-]`); der Wert darf Leerzeichen und Semikolons enthalten (z. B. Perl-Code), aber keine Steuerzeichen. Jedes Semikolon des Werts wird vor dem Senden zu `;;` verdoppelt, damit FHEM es als Teil des Werts liest und nicht als Befehlstrenner. FHEM liest das erste Argument von `attr`/`deleteattr` als devspec; der Gerätename wird deshalb als verankerter, maskierter Ausdruck `^name$` gesendet (`.` wird zu `\\.`). So trifft der Befehl genau dieses Gerät, nie mehrere, und ein Name wie `-a` wird nicht als Flag gelesen. Vor der Änderung wird der aktuelle Wert best effort per `jsonlist2 <device>` gelesen. Dafür braucht FHEM `allowed` zusätzlich zum Schreibrecht auch das Leserecht; ohne Leserecht läuft die Änderung trotzdem, `previous_state` ist dann `unknown`. Das Ergebnis enthält `previous_state` (`set`: `previous_value` ist der alte Wert; `unset`: Gerät vorhanden, Attribut war nicht gesetzt; `unknown`: nicht lesbar, dann nicht durch Löschen zurückrollen) und `previous_value`. FHEM `allowed` autorisiert weiterhin.

Nach der globalen Freigabe entscheidet FHEM über die Berechtigung. Der aktive Endpoint wird beim Serverstart unveränderlich gebunden und kann von MCP-Aufrufern weder gewählt noch überschrieben werden. Aktive CSRF- und Befehlsanfragen lehnen sämtliche HTTP-Redirects als Fehler ab. Empfohlen wird eine dedizierte `apiWeb`-FHEMWEB-Instanz mit einem eng konfigurierten `allowed`-Device, `allowfrom`, HTTPS, Authentifizierung und aktivem CSRF-Schutz. GET kann abhängig vom Modul blockieren oder Nebenwirkungen haben; SET verändert ausdrücklich den Laufzeitzustand. Freie FHEM-Befehle und `devspec` werden weiterhin nicht angeboten.

## IDE/Agent Integration

Für MCP-Clients muss der laufende stdio-Servermodus (`mcp-stdio`) verwendet werden, damit `initialize` und `tools/*` über eine persistente JSON-RPC-Session funktionieren.

Beispiel-Konfiguration:

```json
{
  "mcpServers": {
    "fhem": {
      "command": "python",
      "args": [
        "-m",
        "fhem_mcp",
        "--config-root",
        "/ABSOLUTER/PFAD/ZU/DEINEN/FHEM/CONFIGS",
        "mcp-stdio"
      ]
    }
  }
}
```

## Verbindung testen

```bash
python -m fhem_mcp --config-root /ABSOLUTER/PFAD/ZU/DEINEN/FHEM/CONFIGS mcp-stdio
python -m fhem_mcp --config-root /ABSOLUTER/PFAD/ZU/DEINEN/FHEM/CONFIGS list_devices fhem.cfg
```
