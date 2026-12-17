# Domoticz Ruckus Presence

**Version:** 0.3.0  
**Authors:** Stephan van der Plas & Microsoft Copilot

A Python plugin for Domoticz that detects whether configured devices are present on a **Ruckus Unleashed** Wi-Fi network. It discovers clients through the controller API, updates existing Domoticz switches and can optionally maintain a JSON file for displays such as MagicMirror.

## Features

- A single Unleashed controller query covers clients connected to multiple managed APs.
- Configurable list of people, device MAC addresses and existing Domoticz switch IDX values.
- Adjustable polling interval and a consecutive-miss threshold to reduce false departures during roaming.
- Separate test/active modes for switch updates and JSON writes.
- Working JSON format for MagicMirror's `MMM-JsonTable` module.
- On JSON changes, write to a temporary file and atomically replace the original; create a one-time backup in `ProgramData/RuckusPresence`.

## Tested environment

- Domoticz 2026.4 on Windows, using the 32-bit Python 3.12.10 runtime.
- `aioruckus==0.49` and `cryptography==46.0.7` (32-bit Windows wheel).
- Ruckus Unleashed with three R510 access points.

Other platforms / versions have **not** been validated yet.

## Install

1. Install a Python version compatible with your Domoticz build (match 32/64-bit), then install dependencies in that interpreter; see `requirements.txt`.
2. Copy `plugin.py` into `Domoticz/plugins/RuckusPresence/plugin.py`.
3. Restart Domoticz at a safe time and confirm that the plugin definition is loaded.
4. Under **Setup > Hardware**, add **Ruckus Presence**. Supply your controller IP, login, and a list of people.
5. Begin with **test mode** for switches and **off** for JSON. Review the logs before enabling changes.

### People configuration

Use one entry per line, or separate entries with `|` if your Domoticz form renders a single line:

`Person A;aa:bb:cc:dd:ee:01;1001|Person B;aa:bb:cc:dd:ee:02;1002`

The last field is the IDX of an **existing switch**. This version does not automatically create devices. Avoid using randomised/private MAC addresses that change over time.

### Hardware settings

| Field | Purpose |
| --- | --- |
| Controller IP | Address of your Ruckus Unleashed controller (edit the example default) |
| Username / Password | Unleashed administrator credentials |
| People | `name;MAC;IDX` entries |
| Polling | Interval in seconds (default 5) |
| Absence threshold | Number of consecutive successful polls without the MAC (default 12) |
| Switch control | Test (default) or Active |
| Local Domoticz URL | Empty uses `http://127.0.0.1:8080`; only localhost HTTP accepted |
| thuis.json | Off (default), Test, or Active |

**Note:** 12 × 5 seconds is approximately 60 seconds *plus time spent running requests*. Failed API polls should not count as absence.

## Optional JSON output / MagicMirror

Version 0.3.0 has a **Windows-specific, hardcoded path**: `C:\inetpub\wwwroot\thuis.json`. The path must exist and contain an `items` array with matching person names and the keys shown in `examples/thuis.example.json`. The plugin does not create the initial JSON schema. If you do not use it, leave the JSON setting **Off**. In a future version, the path should be configurable.

An example `MMM-JsonTable` setting is `arrayName: 'items'`. The mirror fetches the JSON from your own web server; do not publish your private IP address or device MAC addresses.

When flipping a person's presence, the plugin updates `icon`, `aanwezig`, and `lastUpdate`. It preserves unchanged entries/timestamps. Make a backup before enabling active writing.

## Troubleshooting

- **Plugin not listed**: ensure the filename is literally `plugin.py` and inspect Domoticz startup logs for plug-in definitions.
- **Hardware creation gives HTTP 403**: inspect the browser Network response. A reverse-proxy/FortiGate WAF may block URL parameters containing an embedded localhost URL. Leaving the optional local URL field blank avoids including that parameter's URL in the request. Do not disable the WAF globally.
- **Plugin starts but nothing switches**: inspect mode (TEST vs ACTIVE), IDX values, and JSON API permissions. Local API reads do not guarantee writes are authorised.
- **Early false absences**: check absence threshold and Wi-Fi roaming. Avoid disruptive AP restarts on an occupied production network.
- **JSON unchanged**: verify JSON mode, file permissions for the Domoticz service account, item names and the hardcoded path.
- **Python import trouble**: ensure Domoticz actually loaded the interpreter into which `aioruckus` was installed.

## Security

Do not commit credentials, personal MAC addresses, private status JSON, logs, or local configurations. Domoticz may transmit hardware form passwords in the query string; WAF/access logs can capture them. Change any previously exposed credentials and restrict access to logs. Run the localhost API with appropriately scoped access; do not assume loopback is exempt from authentication.

## Status and credits

v0.3.0 is confirmed functional on the authors' Windows setup, with tested On/Off switch and JSON transitions. Long-term reliability under controller failures and other operating systems has not yet been validated.

Developed by **Stephan van der Plas & Microsoft Copilot**.
