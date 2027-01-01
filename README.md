# FHEM MCP Server

Ein sicherheitsorientierter MCP-Server, der FHEM-Konfigurationen und ausgewählte Laufzeitdaten sicher für AI-Agenten zugänglich macht. Die Architektur trennt statische Quelldateien bewusst vom autoritativen Zustand einer laufenden FHEM-Instanz.

## Architektur

- **Source View:** Liest `fhem.cfg` und Include-Dateien für Quellzuordnung, Suche und Best-Effort-Validierung.
- **Runtime View:** Fragt eine laufende FHEM-Instanz über HTTP ab: passive Snapshots sowie global aktivierbare Geräte-GETs und -SETs; FHEM `allowed` bleibt die Autorisierungsgrenze.
- **Sandbox Validation:** Ist für spätere Patch-Validierung vorgesehen; Produktions-FHEM wird nicht verändert.

Der Parser bildet FHEM absichtlich nicht vollständig nach. FHEMs Parser ist mit der Ausführung von Befehlen und dem Aufbau von Perl-Laufzeitstrukturen gekoppelt; für den aktiven Zustand bleibt daher die Runtime View maßgeblich.

## Aktueller Funktionsumfang

- Lesen von FHEM-Config-Dateien (`*.cfg`)
- Best-Effort Parsing von:
  - `define`
  - `attr`
  - `include`
- Quellpositions-Tracking (Datei + Zeilennummer)
- Read-only Tool-Funktionen (kein Write/Apply)
- Autoritativer Runtime-Snapshot eines einzelnen Geräts per FHEM-HTTP/`jsonlist2`
- Unabhängig aktivierbare gerätespezifische FHEM-GETs und -SETs über HTTP
- Optionaler [Sichtbarkeitsfilter für Geräte](#sichtbarkeitsfilter-für-geräte), den der Betreiber beim Start festlegt
- MCP Tool-Schemas sind über Pydantic-Modelle typisiert und werden als JSON-Schema für MCP generiert

Nicht enthalten:

- Vollständiger Runtime View Adapter (Telnet, freie `devspec`- und Massenabfragen)
- Separate State-/Readings-Komfort-Tools
- Patch-Proposal/Preview/Validation
- Produktionsänderungen an FHEM
- Freie FHEM-Befehle wie `delete`, `shutdown`, `rereadcfg`, `define` oder ein freier `attr`-Aufruf (erlaubt sind nur die festen Formen von `set_live_attr_http` und `delete_live_attr_http`)
- Vollständige FHEM-kompatible Parser-Reimplementierung

## Implementierte MCP-Server-Funktionen

| Methode | Kurzbeschreibung | Beispiel-Output |
|---|---|---|
| `list_config_files()` | Listet alle `.cfg`-Dateien unterhalb des Config-Roots. | `["fhem.cfg", "extras.cfg"]` |
| `read_config_file(relative_path)` | Liest den Rohinhalt einer Config-Datei. | `"define lamp dummy\nattr lamp alias Living Room Lamp"` |
| `read_live_config_http(base_url?, config_path?, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)` | Liest eine Live-Config read-only per FHEM-HTTP (`cmd=style edit ...`), holt `fwcsrf` dynamisch (oder nutzt Override) unterstützt optional Basic Auth und optionale CA-Parameter für TLS-Verifikation. | `"define lamp dummy\n..."` |
| `read_live_log_http(base_url?, log_path?, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?, contains?, regex?, since?, until?, max_lines?, ignore_case?, response_format?, cursor?, context_lines?)` | Liest ein Live-Log read-only per FHEM-HTTP (`cmd=style edit ...`) und erlaubt optionale Zeilenfilter (Substring/Regex/Zeitfenster/Limit). Der additive paged-Modus liefert unveränderte Originalzeilen mit Cursor und optionalen Kontextzeilen. | `"2026.05.25 12:00:00 1: ..."` |
| `list_live_logs_http(base_url?, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)` | Listet verfügbare Live-Logs read-only per FHEM-HTTP (`cmd=jsonlist2 TYPE=FileLog`) inkl. Log-Pattern und aktueller Datei je FileLog-Device. | `{"log_patterns":["./log/fhem-%Y-%m-%d.log"]}` |
| `observe_live_events_http(base_url?, duration_seconds?, event_monitor_filter?, device_regex?, event_regex?, max_events?, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)` | Beobachtet den FHEMWEB Event Monitor read-only für eine begrenzte Zeit per HTTP-Longpoll (`inform=type=raw;filter=...;fmt=JSON`), nutzt einen Raw-Event-Regex (`TYPE=<type>` wird übersetzt) und liefert Events plus Zusammenfassung. | `{"event_count":2,"summary":{"devices":{"lamp":2}}}` |
| `list_live_devices_http(base_url?, name_contains?, room?, type?, generic_device_type?, limit?, cursor?, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)` | Listet oder [sucht](#geräte-suchen) Geräte der laufenden FHEM-Instanz read-only per fest eingebautem `jsonlist2 .* TYPE alias room genericDeviceType`. Filter werden lokal ausgewertet und nie an FHEM gesendet. | `{"columns":["name","type","alias","room","genericDeviceType"],"rows":[["lamp","dummy","Stehlampe","Wohnzimmer","light"]]}` |
| `get_live_device_http(base_url?, device_name, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)` | Liest genau ein aktives Gerät read-only per FHEM-HTTP (`cmd=jsonlist2 <device_name>`). Freie `devspec`-Ausdrücke und FHEM-Befehle sind nicht erlaubt. | `{"name":"lamp","internals":{"TYPE":"dummy"},"attributes":{"room":"Living"},"readings":{"state":{"value":"on","time":"2026-07-15 12:00:00"}},"possible_sets":"off on","possible_attributes":"room alias"}` |
| `run_live_get_http(device_name, get_parameters, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)` | Führt bei globalem `--enable-get` einen gerätespezifischen FHEM-GET aus; FHEM/`allowed` autorisiert den Zugriff. | `{"device_name":"Weather","get_option":"forecast","get_parameters":"forecast tomorrow","response":"sunny"}` |
| `set_live_attr_http(device_name, attribute_name, value, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)` | Setzt oder ändert bei globalem `--enable-set` ein Attribut eines Geräts (`attr`), auch [mehrzeilig](#mehrzeilige-attribute); liefert `previous_state` (`set`/`unset`/`unknown`) und `previous_value` (best effort, braucht Leserecht `jsonlist2`). | `{"device_name":"lamp","attribute_name":"room","action":"set","value":"Kitchen","previous_state":"unset","previous_value":null,"response":""}` |
| `delete_live_attr_http(device_name, attribute_name, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)` | Entfernt bei globalem `--enable-set` ein Attribut eines Geräts (`deleteattr`). | `{"device_name":"lamp","attribute_name":"room","action":"delete","value":null,"previous_state":"set","previous_value":"Kitchen","response":""}` |
| `run_live_set_http(device_name, set_parameters, fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)` | Führt bei globalem `--enable-set` einen gerätespezifischen FHEM-SET aus; FHEM/`allowed` autorisiert den Zugriff. | `{"device_name":"lamp","set_option":"on","set_parameters":"on","response":""}` |
| `list_changed_devices_http(fwcsrf?, timeout_seconds?, username?, password?, ca_file?, ca_path?)` | Liest bei globalem `--enable-get` die ungespeicherten FHEM-Strukturänderungen per fest eingebautem `save ?` (ohne Speichern, ohne Perl-Auswertung) und leitet die betroffenen Geräte ab. `device` ist `null`, wenn FHEM den Gerätenamen nicht gespeichert hat (`define`, `modify`, `configdb`). | `{"entries":[{"command":"attr","device":"lamp","detail":"lamp room Wohnzimmer"}],"devices":["lamp"]}` |
| `list_devices(relative_path, format?, include_source?, limit?, cursor?, name_contains?, room?, type?, generic_device_type?)` | Listet oder [sucht](#geräte-suchen) Geräte aus Entry-Config inkl. Includes mit Typ, Source-Position, Alias, Raum und `genericDeviceType`. | `[{"name":"lamp","device_type":"dummy","source_file":".../fhem.cfg","source_line":2,"alias":"Living Room Lamp","room":null,"generic_device_type":null}]` |
| `get_device(relative_path, device_name)` | Liefert ein Gerät mit `define`-Details und allen zugehörigen `attr`-Einträgen. | `{"name":"lamp","device_type":"dummy","attributes":[...]} ` |
| `list_groups(relative_path?, group_name?)` | Wertet `attr <device> group ...` aus und gruppiert auf Gruppenname. | `{"Licht":["tempSensor"],"Klima":["tempSensor"]}` |
| `list_rooms(relative_path?)` | Wertet `attr <device> room ...` inkl. Mehrfachräume/Hierarchien aus. | `{"Sensors":["tempSensor"],"system->Datenbank":["tempSensor"]}` |
| `list_attributes(relative_path, device_name?)` | Gibt Attribute je Gerät oder für ein einzelnes Gerät strukturiert zurück. | `{"tempSensor":[{"name":"room","value":"Sensors,system->Datenbank"}]}` |
| `find_devices_by_attr(relative_path, attribute, value?)` | Findet Geräte mit bestimmtem Attribut, optional mit exaktem Wert. | `[{"name":"tempSensor","matching_attribute":"genericDeviceType","matching_value":"light"}]` |
| `find_devices_by_type(relative_path, device_type)` | Findet Geräte eines bestimmten Typs. | `[{"name":"tempSensor","device_type":"MQTT2_DEVICE"}]` |
| `list_includes(relative_path)` | Zeigt Include-Struktur mit Auflösung und Existenzstatus. | `[{"include_path":"extras.cfg","resolved_path":"extras.cfg","exists":true}]` |
| `list_config_summary(relative_path?)` | Liefert Kurzüberblick über Geräte, Typen, Raum-/Gruppenzuordnungen und Quellen. | `{"device_count":2,"type_counts":{"MQTT2_DEVICE":1,"dummy":1}}` |
| `search_config(pattern, relative_path?)` | Sucht Textmuster in Configs (bei Entry-File inkl. Include-Baum). | `[{"file":"extras.cfg","line":2,"text":"attr tempSensor room Sensors,system->Datenbank"}]` |
| `validate_config(relative_path?)` | Basisprüfung auf doppelte Geräte, kaputte `define/attr` und fehlende Includes. | `{"errors":[{"type":"missing_include","include_path":"missing.cfg"}]}` |
| `get_device_full(device_name)` | Sucht Gerät repo-weit und liefert vollständige Device-Struktur. | `{"name":"tempSensor","device_type":"MQTT2_DEVICE","attributes":[...]} ` |

`get_live_device_http` liefert bei einem unbekannten Gerät `null`. Bei einem Treffer ist die normalisierte Antwort immer ein Objekt mit `name`, `internals`, `attributes`, `readings`, `possible_sets` und `possible_attributes`. `internals` und `attributes` sind Schlüssel/Wert-Objekte; jedes Reading enthält `value` und `time`. Der Aufruf liest ausschließlich Laufzeitdaten und führt insbesondere kein `set`, `delete`, `shutdown` oder `rereadcfg` aus.

Bei allen read-only HTTP-Tools ist `base_url` im MCP-Aufruf optional. Ohne Angabe verwenden sie die beim Serverstart mit `--active-runtime-base-url` konfigurierte URL; eine im Tool-Aufruf angegebene URL überschreibt diesen Default. Phase-2-GET/SET akzeptieren weiterhin keinen URL-Override.

### Beispiel: aktives Gerät abfragen

```bash
fhem-mcp \
  --config-root /ABSOLUTER/PFAD/ZU/DEINEN/FHEM/CONFIGS \
  get_live_device_http \
  https://fhem.example:8083/fhem \
  lamp
```

Der gleiche Aufruf steht MCP-Clients als Tool `get_live_device_http` zur Verfügung. Für geschützte Instanzen unterstützt das Tool zusätzlich Basic Auth, einen optionalen CSRF-Token und eigene CA-Pfade für TLS.

### Phase-2-Zugriff: aktive FHEM-GETs und -SETs

Diese bewusst aufgenommene Phase-2-Erweiterung liegt außerhalb des weiterhin unveränderten Phase-1-Read-only-Scopes. Sie muss vom Betreiber ausdrücklich aktiviert werden.

GET und SET sind standardmäßig deaktiviert und werden unabhängig beim Serverstart freigeschaltet: Sobald einer der Schalter aktiv ist, muss der Betreiber denselben Startprozess mit `--active-runtime-base-url` fest an den vorgesehenen, durch `allowed` geschützten FHEMWEB-Endpunkt binden.

```bash
# GET aktivieren
fhem-mcp \
  --config-root /ABSOLUTER/PFAD/ZU/DEINEN/FHEM/CONFIGS \
  --enable-get \
  --active-runtime-base-url https://fhem.example:8083/fhem \
  run_live_get_http Weather "forecast tomorrow"

# SET aktivieren
fhem-mcp \
  --config-root /ABSOLUTER/PFAD/ZU/DEINEN/FHEM/CONFIGS \
  --enable-set \
  --active-runtime-base-url https://fhem.example:8083/fhem \
  run_live_set_http lamp "on"
```

Die Schalter gelten ebenso für `mcp-stdio`. Der MCP-Server setzt ausschließlich `get <literal-device> <validated-parameters>` beziehungsweise `set <literal-device> <validated-parameters>` zusammen. Bei GET und SET sind freie `devspec`, Semikolon, NUL, Zeilenumbrüche und andere Steuerzeichen verboten; für Attributwerte gelten die Regeln unter [Mehrzeilige Attribute](#mehrzeilige-attribute). Die FHEM-Antwort steht in `response`; Secrets darin werden [maskiert](#secret-maskierung).

Nach der globalen Aktivierung übernimmt FHEM die Autorisierung. MCP-Aufrufer können diesen gebundenen Endpoint weder auswählen noch überschreiben. Aktive CSRF- und Befehlsanfragen folgen keinen HTTP-Redirects; jede 30x-Antwort wird als Fehler zurückgegeben. Für externe Automation wird eine dedizierte FHEMWEB-Instanz (`apiWeb`) empfohlen, die durch ein `allowed`-Device auf die gewünschten Benutzer, Geräte und Befehle begrenzt ist. Zusätzlich sollten `allowfrom`, HTTPS, Basic Auth und CSRF-Schutz passend konfiguriert bleiben. Der MCP-Server bildet diese FHEM-Policy bewusst nicht nach.

GET ist nicht universell nebenwirkungsfrei; SET verändert den FHEM-Laufzeitzustand ausdrücklich. Beide sind **active runtime access**. `get_live_device_http` bleibt davon getrennt und liefert ausschließlich einen passiven `jsonlist2`-Snapshot. Andere FHEM-Kommandos wie `delete`, `shutdown`, `rereadcfg`, `define` oder `attr` werden nicht angeboten.

### Mehrzeilige Attribute

`set_live_attr_http` setzt ein- und mehrzeilige Attribute, mit und ohne Perl-Code (z. B. `devStateIcon`, `stateFormat`, `userReadings`). `value` wird so übergeben, wie er im FHEMWEB-Editor steht:

- echte Zeilenumbrüche, keine `\` am Zeilenende als Fortsetzungszeichen (das schreibt FHEM beim `save` selbst);
- `;` nur einfach. Der Server verdoppelt es für die Befehlszeile. Ein `;;` aus der `fhem.cfg` würde so als `;;` gespeichert.

Zeilenumbruch und Tab sind erlaubt, `\r\n` wird als `\n` gespeichert, alle anderen Steuerzeichen werden abgelehnt. Leerzeichen und Umbrüche am Anfang und Ende entfallen.

Text ohne Perl:

```json
{"device_name": "lamp", "attribute_name": "devStateIcon", "value": "on:ios-on\noff:ios-off"}
```

Perl:

```json
{"device_name": "lamp", "attribute_name": "stateFormat", "value": "{\n  my $v = ReadingsVal($name,'state','?');\n  uc($v)\n}"}
```

In der CLI lässt sich der Wert aus einer Datei übergeben:

```bash
fhem-mcp \
  --config-root /ABSOLUTER/PFAD/ZU/DEINEN/FHEM/CONFIGS \
  --enable-set \
  --active-runtime-base-url https://fhem.example:8083/fhem \
  set_live_attr_http lamp stateFormat "$(cat stateFormat.pl)"
```

Die statischen Config-Werkzeuge (`get_device`, `list_attributes` usw.) ziehen Fortsetzungszeilen aus `fhem.cfg` weiterhin zu einer Zeile zusammen. Den unveränderten Wert liefert `get_live_device_http`.

#### Integrationstest gegen eine FHEM-Testinstanz

`tests/test_live_fhem.py` läuft nur, wenn `FHEM_MCP_TEST_URL` gesetzt ist. Der Test legt ein Dummy-Gerät an und führt `save` und `rereadcfg` aus, deshalb **nie gegen eine produktive Instanz** starten.

```bash
docker run -d --name fhem-mcp-test -p 8083:8083 ghcr.io/fhem/fhem-minimal-docker:5.6.4-bookworm
FHEM_MCP_TEST_URL=http://localhost:8083/fhem pytest tests/test_live_fhem.py
docker rm -f fhem-mcp-test
```

> **Breaking Change ab 2.0.0:** Die Maskierung ist standardmäßig aktiv. Ausgaben, die bisher Rohtext waren, enthalten an geheimen Stellen `***`.

Passwörter, Tokens und andere Secrets werden durch `***` ersetzt, bevor Daten den Server verlassen. Das gilt für MCP und CLI und für alle Ausgabewege: Config lesen und durchsuchen, Geräte und Attribute, Live-Gerät, Live-Config, Logs, Events, GET-/SET-Antworten, ungespeicherte Änderungen und die Fehlermeldungen der MCP-Tools.

**Was maskiert wird**

- Readings, Attribute und Internals mit geheimem Namen:
  - als Teil des Namens: `password`, `passwd`, `passphrase`, `token`, `secret`, `apikey`/`api_key`, `credential`, `privatekey`, `passwort`, `kennwort`, `aeskey`, `hmkey`
  - nur als eigenes Wort (auch in CamelCase wie `devicePIN`): `pass`, `pwd`, `pw`, `userpw`, `userpass`, `mqttpass`, `mqttpw`, `userpin`, `pin`, `pincode`, `auth`, `authorization`, `authkey`, `cookie`, `psk`
- Zugangsdaten in URLs (`https://user:pass@host` → `https://***:***@host`, `https://token@host` → `https://***@host`)
- Muster wie `password=...` und `"token": "..."` in Werten, Logzeilen und `DEF`; `Authorization`- und `Cookie`-Angaben vollständig
- Ein Wert ohne Anführungszeichen wird bis zum Zeilenende maskiert (in URL-Parametern bis zum nächsten `&`), lieber zu viel als zu wenig
- FHEM-Befehle wie `attr <device> password <wert>` in Config, Statefile und Log
- Versteckte Readings und Internals (Name beginnt mit `.`) werden bei Live-Gerät und Events nicht ausgegeben; in `setreading`-, `setstate`- und FileLog-Zeilen wird ihr Wert maskiert.

**Verhalten bei aktiver Maskierung**

- Gefiltert und gesucht wird auf den maskierten Daten (`contains`, `regex`, `event_regex`, `search_config`, `find_devices_by_attr`, Geräte-Suche). Nach einem Secret lässt sich nicht suchen.
- `event_monitor_filter` wird nicht an FHEM übergeben, sondern lokal (als Python-Regex) auf `<Datum> <Zeit> <Typ> <Gerät> <Event>` angewendet. FHEM sendet dafür alle Events; Datum und Zeit sind die Empfangszeit.
- Nennt ein GET oder SET einen geheimen Namen, ist die gesamte Antwort `***`.
- `set_live_attr_http` und `run_live_set_http` lehnen Eingaben ab, in denen `***` an der Stelle eines Secrets steht, damit ein maskierter Wert nicht das echte Secret überschreibt.
- `previous_value` eines geheimen Attributs ist `***`; ein solches Attribut kann nicht automatisch zurückgesetzt werden.

**Abschalten**

Nur der Betreiber kann die Maskierung beim Serverstart abschalten; MCP-Clients haben dafür keinen Parameter:

```bash
fhem-mcp --config-root /config --no-mask-secrets mcp-stdio
```

Dann werden Config, Logs und Laufzeitdaten unverändert als Rohtext ausgegeben.

**Grenzen**

Die Erkennung beruht auf Namen und Mustern. Sie ist keine Sicherheitsgrenze; FHEM `allowed` und Dateirechte bleiben maßgeblich. Nicht erkannt werden insbesondere Passwörter als bloßes Argument in `DEF` (z. B. `define x Modul host user geheim`), Secrets unter unauffälligen Namen oder in Perl-Code und Freitext ohne Schlüsselwort in Logs oder GET-Antworten.

## Parser-Verhalten

Der Parser ist absichtlich **best-effort**:

- ignoriert Leerzeilen und Kommentare (`# ...`)
- ignoriert Perl-Block-Zeilen, die mit `{` beginnen
- unterstützt einfache mehrzeilige Einträge per Zeilenfortsetzung mit `\`
- parst keine komplexen Perl-Strukturen und keine Laufzeit-semantische Auflösung

## Releases

Images werden nur für Releases veröffentlicht. Die verfügbaren Versionen stehen
unter [Releases](https://github.com/sidey79/fhem-mcp/releases).

- Patch-Releases entstehen wöchentlich (montags), wenn sich seit dem letzten
  Release imagerelevante Dateien geändert haben. Die Dateien auf `main` nennen
  die zuletzt per Pull Request gesetzte Version, neuere Patch-Versionen stehen
  nur in den Releases und am jeweiligen Tag.
- Das erste Release sowie Minor- und Major-Releases werden von Hand gestartet:
  Actions → `release` → „Run workflow“ mit Modus `version`.
- Modus `dry-run` zeigt, was der Wochenlauf tun würde, ohne etwas zu ändern.
- Ein Pre-Release auf GitHub erhält ein Image mit seiner Versionsnummer,
  verschiebt aber `latest` nicht und zählt nicht als letztes Release.

### Abgebrochene Releases

Bricht ein Release nach dem Image-Push ab, führt der nächste Lauf (oder „Re-run
failed jobs“) es aus demselben Commit zu Ende. Ein veröffentlichtes Image wird
dabei nicht überschrieben. Meldet der Lauf ein vorhandenes Image „without a
recorded commit“, stammt es nicht aus diesem Workflow: Dann den Commit, aus dem
es gebaut wurde, als `vX.Y.Z` taggen und das Tag pushen, oder eine neue Version
setzen. Das gilt für `0.11.2`; das erste Release braucht also eine neuere Version
oder das Tag `v0.11.2` von Hand.

## Installation

Für den normalen Betrieb wird ausschließlich das veröffentlichte Docker-Image
`ghcr.io/sidey79/fhem-mcp:2.3.0` verwendet. Wähle abhängig vom MCP-Client
einen der beiden Transportwege.

### a) stdio

Den MCP-Server im Agent-Host direkt mit dem veröffentlichten GHCR-Image über
`docker run` starten. Wichtig ist `-i` (stdio offen lassen) und ein
Read-only-Mount auf den FHEM-Config-Ordner:

```json
{
  "mcpServers": {
    "fhem": {
      "command": "docker",
      "args": [
        "run",
        "--rm",
        "-i",
        "-v",
        "/ABSOLUTER/PFAD/ZU/DEINEN/FHEM/CONFIGS:/config:ro",
        "ghcr.io/sidey79/fhem-mcp:2.3.0",
        "--config-root",
        "/config",
        "mcp-stdio"
      ]
    }
  }
}
```

Hinweise:

- Der Host-Pfad muss absolut sein.
- `:ro` hält den Zugriff im Container read-only.
- Falls dein Agent in einem Container läuft, muss der Mount-Pfad aus Sicht dieses Agent-Containers gültig sein.

### b) Streamable HTTP

> **Breaking Change ab 1.0.0:** Die Bridge prüft den `Host`-Header. Clients,
> die sie unter einem anderen Namen als `fhem-mcp-http:8000` ansprechen,
> erhalten `421 Misdirected Request`, bis der Name per `--allowed-host`
> freigegeben ist. Siehe
> [`docs/streamable-http.md`](docs/streamable-http.md#erlaubte-hostnamen).

Die optionale Bridge stellt denselben stdio-Server im gemeinsamen Docker-Netz
unter `http://fhem-mcp-http:8000/mcp` als zustandsbehaftetes Streamable HTTP
bereit. Sie veröffentlicht keinen Host-Port und aktiviert weder GET noch SET.

```bash
export FHEM_CONFIG_PATH=/ABSOLUTER/PFAD/ZU/DEINEN/FHEM/CONFIGS
docker compose up -d
```

Open WebUI verwendet den Typ **MCP (Streamable HTTP)**, n8n das **MCP Client
Tool** mit Streamable-HTTP-Transport. Beide Clients müssen dem benannten Netz
`fhem-mcp` beitreten. Die Betriebs- und Sicherheitshinweise stehen in
[`docs/streamable-http.md`](docs/streamable-http.md). Eine Veröffentlichung auf
Host, LAN oder Internet erfordert einen separaten authentifizierenden
TLS-Reverse-Proxy.

Weitere Details zu Variante b stehen in
[`docs/streamable-http.md`](docs/streamable-http.md).

## Tests ausführen

```bash
pytest
```


## Geräte suchen

`list_devices` sucht in der Config, `list_live_devices_http` in der laufenden FHEM-Instanz. Beide kennen dieselben Filter:

| Filter | Trifft, wenn |
|---|---|
| `name_contains` | der Text im Gerätenamen **oder** Alias vorkommt |
| `room` | das Gerät in diesem Raum liegt (vollständiger Name, z. B. `Haus->Küche`; mehrere Räume je Gerät werden berücksichtigt) |
| `type` | der FHEM-Typ vollständig übereinstimmt |
| `generic_device_type` | das Attribut `genericDeviceType` vollständig übereinstimmt |

Groß- und Kleinschreibung ist egal. Mehrere Filter gelten gemeinsam (UND). Leere Filter werden abgelehnt.

```json
{"name_contains": "licht", "room": "Wohnzimmer", "limit": 50}
```

- `list_devices` wertet `limit` und `cursor` nur mit `"format": "table"` aus. Ohne diese Angabe (Standard `full`) kommen alle Treffer zurück.
- `list_live_devices_http` liefert immer eine nach Name sortierte Tabelle mit höchstens `limit` Zeilen (Standard 100, maximal 500). Die nächste Seite gibt es mit `cursor` und denselben Filtern.
- Der Live-Zugriff ist passiv und braucht kein `--enable-get`. Geräte, die FHEM `allowed` sperrt oder die das Attribut `ignore` tragen, fehlen im Ergebnis.
- Als Spalte enthält `room` den vollständigen Attributwert, z. B. `Sensors,system->Datenbank`.

## Sichtbarkeitsfilter für Geräte

Der Betreiber kann beim Start festlegen, welche Geräte ein MCP-Client sieht. Ein verstecktes Gerät verhält sich wie ein nicht vorhandenes. Der Aufrufer kann den Filter nicht ändern. Ohne diese Optionen ändert sich nichts.

```bash
fhem-mcp \
  --config-root /opt/fhem \
  --visible-devices 'room=Küche|Bad,TYPE=HUE.*,Test_.*' \
  --hidden-devices 'group=Alarm,WEB.*,TYPE=MQTT2_DEVICE:FILTER=room=Keller' \
  mcp-stdio
```

| Option | Umgebungsvariable | Wirkung |
|---|---|---|
| `--visible-devices <devspec>` | `FHEM_MCP_VISIBLE_DEVICES` | nur diese Geräte sind sichtbar |
| `--hidden-devices <devspec>` | `FHEM_MCP_HIDDEN_DEVICES` | diese Geräte sind nie sichtbar |
| `--visibility-config <datei>` | – | Wurzeldatei der Config-Sicht, relativ zum Config-Root (Standard `fhem.cfg`) |
| `--allow-unfiltered-logs` | `FHEM_MCP_ALLOW_UNFILTERED_LOGS` | gibt die Log-Tools frei, **ohne Filterung** |
| `--filter-ca-file <datei>` | – | CA-Datei für die eigene Abfrage des Filters |
| – | `FHEM_MCP_FILTER_USERNAME`, `FHEM_MCP_FILTER_PASSWORD_FILE` | Zugang für die Abfrage des Filters |

Die Kommandozeile hat Vorrang vor der Umgebung. Eine leere Variable gilt nicht als „nicht gesetzt“, sondern beendet den Start mit Fehler.

### devspec-Teilmenge

`fhem-mcp` wertet die Ausdrücke selbst aus, angelehnt an FHEMs `devspec2array`:

| Form | Bedeutung |
|---|---|
| `lamp`, `WEB.*`, `NAME=WEB.*` | Name, Regex über den ganzen Namen |
| `TYPE=HM.*` | Typ, Regex über den ganzen Wert |
| `room=Bad`, `group=Alarm` | ein Eintrag der Kommaliste |
| `a,b` | Vereinigung |
| `a:FILTER=b` | Schnittmenge |

Groß- und Kleinschreibung zählt. Die Regex ist Python, nicht Perl. Das Komma trennt immer Elemente. Andere Schlüssel, Operatoren (`!=`, `~`, `<`, `>`), `i:`/`r:`/`a:`, `{Perl}` und ungültige Regex beenden den Start mit Fehler. Ein Element, das kein Gerät trifft, erzeugt eine Warnung auf stderr. Anders als FHEM behandelt `fhem-mcp` auch einen exakten Namen als Regex: `a.b` trifft auch `aXb`.

### Welche Geräte sichtbar sind

Ein Gerät ist sichtbar, wenn es `--visible-devices` entspricht (falls gesetzt) und nicht `--hidden-devices`, und zwar in **jeder** Sicht, die es kennt:

- **Config:** der Include-Baum der Wurzeldatei, unabhängig vom `relative_path` des Aufrufs. Fehlt die Datei oder ist ein Include nicht lesbar, brechen die Tools mit Fehler ab. Geräte außerhalb dieses Baums sind versteckt.
- **Live:** die laufende Instanz (`jsonlist2 .* TYPE room group`), sofern `--active-runtime-base-url` gesetzt ist. Live-Tools ohne diese Option fragen die `base_url` des Aufrufs.

Ein neues, noch nicht geladenes Gerät entscheidet also die Config, ein noch nicht gespeichertes die Instanz. Versteckt eine der beiden Sichten ein Gerät, ist es überall versteckt.

Ist FHEM nicht erreichbar, arbeiten die Config-Tools nur mit der Config weiter und melden das auf stderr. Ein Anmeldefehler oder eine unverständliche Antwort ist dagegen ein Fehler. Verlangt FHEM eine Anmeldung, braucht der Filter eigene Zugangsdaten; der Benutzer muss alle Geräte lesen dürfen, sonst fehlt der Live-Sicht ein Teil. Geräte mit dem Attribut `ignore` kennt nur die Config-Sicht.

### Verhalten der Tools

| Tools | Bei aktivem Filter |
|---|---|
| `list_devices`, `get_device`, `get_device_full`, `list_attributes`, `find_devices_by_*`, `list_rooms`, `list_groups`, `list_config_summary` | nur sichtbare Geräte |
| `search_config` | nur `define`/`attr` sichtbarer Geräte, keine Kommentare, Perl-Blöcke, `include`-Zeilen oder mit `;` verketteten Befehle |
| `validate_config` | nur Befunde zu sichtbaren Geräten (und zu Dateien); Antwort enthält `"filtered": true` |
| `list_config_files`, `list_includes` | unverändert |
| `read_config_file`, `read_live_config_http` | gesperrt |
| `list_live_devices_http`, `get_live_device_http` | nur sichtbare Geräte |
| `run_live_get_http`, `run_live_set_http`, `set_live_attr_http`, `delete_live_attr_http` | nur für geladene, sichtbare Geräte mit exakt diesem Namen; `set` lehnt `[Gerät:Reading]` und `{(...)}` ab |
| `observe_live_events_http` | nur Events sichtbarer Geräte; Events von `global` entfallen immer; `event_monitor_filter` wertet `fhem-mcp` selbst aus |
| `list_changed_devices_http` | nur Einträge zu sichtbaren Geräten; Einträge ohne erkennbares Gerät entfallen, `rename` nur bei sichtbarem altem und neuem Namen; `detail` ist leer, sobald ein Eintrag entfällt oder mehrere zusammengelaufen sein können |
| `read_live_log_http`, `list_live_logs_http` | gesperrt, außer mit `--allow-unfiltered-logs` |

### Grenzen

Der Filter begrenzt, was ein Client direkt anspricht. Er ersetzt FHEM `allowed` **nicht**.

- Mit `--allow-unfiltered-logs` sind Namen, Zustände und Fehlermeldungen versteckter Geräte lesbar, auch deren eigene Logdateien. Logdateien müssen dann auf `.log` enden und dürfen keinen Leerraum im Pfad haben.
- Sichtbare Geräte können versteckte nennen oder steuern (`structure`, `notify`, `DOIF`, `DEF`, Readings, Event-Texte, Antworten auf GET/SET).
- `get` auf `DbLog`, `FileLog` oder ähnliche Geräte liefert auch Daten versteckter Geräte. Solche Geräte mit verstecken.
- Mit `--enable-set` kann ein Client per `set_live_attr_http` Perl in Attribute sichtbarer Geräte schreiben und damit alles erreichen. Dann ist der Filter keine Sicherheitsgrenze.
- Ändert ein Client `room`/`group` so, dass ein Gerät nicht mehr passt, kann er das über MCP nicht zurücknehmen.
- Wer die Config-Dateien ändern kann, bestimmt die Sichtbarkeit noch nicht geladener Geräte, ohne Live-Sicht die aller Geräte in den Config-Tools.
- Der Config-Parser kennt nur literale `define` und `attr`. Ein `attr TYPE=x room y` sieht erst die Live-Sicht.

## LLM-optimierte Ausgabeformate

Die erste additive Ausbaustufe stellt für `list_devices` eine tokenarme Tabellenausgabe bereit. Ohne `format` bleibt die bisherige Ausgabe erhalten.

```json
{
  "relative_path": "fhem.cfg",
  "format": "table",
  "include_source": false,
  "limit": 100,
  "cursor": null
}
```

Die Antwort überträgt Spaltennamen nur einmal und unterstützt begrenzte, fortsetzbare Ergebnisse. Eine kompakte Meta-Sektion kennzeichnet ausgelassene Daten und zeigt dem LLM die Parameter für einen Folgeaufruf:

```json
{
  "meta": {
    "format": "table",
    "complete": false,
    "omitted": ["source"],
    "request_details": {"include_source": true}
  },
  "columns": ["name", "type", "alias", "room", "genericDeviceType"],
  "rows": [["lamp", "dummy", "Living Room Lamp", null, null]],
  "count": 1,
  "truncated": false
}
```

Bei paginierten Tabellenantworten enthält `omitted` außerdem `"remaining_rows"`; `request_more.cursor` entspricht `next_cursor` und führt die Pagination mit unverändertem Spaltenschema fort. `request_details` beschreibt davon getrennt einen erneuten Abruf ausgelassener Detailfelder.

`get_device` unterstützt zusätzlich `format="compact"`. Dabei werden Attribute als Map ausgegeben; Quellreferenzen und Definitionsteile sind über `include_source` beziehungsweise `include_raw` optional. Compact-Geräte nennen in `meta.omitted` insbesondere ausgelassene Quellen, Definitionen und Rohzeilen. Mit `request_more: {"format": "full"}` ist der vollständige Folgeaufruf explizit beschrieben.

Die vollständigen Legacy-Ausgaben bleiben in Version 0.8 über `format="full"` der Standard. Weitere Listenwerkzeuge werden nach demselben DTO-Vertrag schrittweise ergänzt.


### Exakte und paginierte Logsuche

Logs bleiben absichtlich Rohtext: Treffer werden weder normalisiert noch zusammengefasst; nur Secrets werden [maskiert](#secret-maskierung). Der kompatible Standard `response_format="text"` liefert weiterhin eine Zeichenkette. Für große Treffermengen liefert `response_format="paged"` einen kleinen Envelope um die Originalzeilen:

```json
{
  "base_url": "https://fhem.example:8088/fhem",
  "contains": "ERROR",
  "since": "2026-07-31 18:00:00",
  "max_lines": 100,
  "response_format": "paged",
  "context_lines": 1
}
```

```json
{
  "meta": {
    "format": "raw",
    "complete": false,
    "omitted": ["other_matches"],
    "request_more": {"response_format": "paged", "cursor": "eyJpIjo0MjAsImgiOiJhYmMxMjMiLCJxIjoiZGVmNDU2In0"}
  },
  "text": "2026.07.31 18:05:20 3: exact original log message\n...",
  "matched": 479,
  "returned_matches": 100,
  "returned_lines": 187,
  "truncated": true,
  "next_cursor": "eyJpIjo0MjAsImgiOiJhYmMxMjMiLCJxIjoiZGVmNDU2In0"
}
```

Die Pagination beginnt bei den neuesten Treffern. Cursor sind opak und an die konkrete Trefferzeile sowie die verwendeten Filter gebunden; bei Logrotation, verändertem Anker oder geänderter Abfrage wird ein veralteter Cursor abgelehnt. Innerhalb jeder Seite bleiben Treffer und Kontext chronologisch geordnet. `context_lines` ergänzt originale Nachbarzeilen und kann deshalb dazu führen, dass `returned_lines` größer als `returned_matches` ist. Die Reduktion entsteht ausschließlich durch Filter, Zeitfenster, Limit und Pagination; nicht durch eine verlustbehaftete Umformatierung. FHEM überträgt die Logdatei derzeit weiterhin vollständig zum MCP-Server, der sie anschließend lokal filtert.
