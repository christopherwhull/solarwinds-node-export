# solarwinds-node-export

Reads the node and interface lists straight from the **SolarWinds Orion MSSQL database** and writes the host-list files that feed the network check scripts:

| File | Contents | Feeds |
|---|---|---|
| `nxos-switches.txt` | Cisco Nexus (NX-OS) switches | `cisco-nxos-pre-change.sh -f` ([cisco-switch-precheck](https://github.com/christopherwhull/cisco-switch-precheck)) |
| `ios-switches.txt` | Other Cisco IOS / IOS-XE devices | `cisco-ios-pre-change.sh -f` ([cisco-switch-precheck](https://github.com/christopherwhull/cisco-switch-precheck)) |
| `wlc-controllers.txt` | Catalyst 9800 wireless controllers | `wlc-ap-inventory.sh -f` ([cisco-wlc-ap-inventory](https://github.com/christopherwhull/cisco-wlc-ap-inventory)) |
| `f5-bigip.txt` | F5 BIG-IP | [f5-ucs-backup](https://github.com/christopherwhull/f5-ucs-backup), [f5-apm-session-report](https://github.com/christopherwhull/f5-apm-session-report) |
| `nodes.csv` | Every node read, and which list it went into | Review |
| `interfaces.csv` | Every interface on those nodes, with status and speed | Review |

Host files are one host per line with `#` comments, the format the scripts' `-f` option reads.

Full documentation: https://christopherwhull.github.io/solarwinds-node-export/

## Requirements

- Python 3.6 or later
- `pyodbc`: `python3 -m pip install pyodbc`
- Microsoft **ODBC Driver 17 or 18 for SQL Server**
- Network access from this machine to the SQL Server (TCP 1433 by default)
- A **read-only** SQL login (`db_datareader` on the Orion database), or a Windows account with the same

## Setup: config.json

All settings are in [`config.json`](config.json), in the same folder as the script. Every setting has a note next to it (keys starting with `_` are notes). Before the first run:

1. Fill in the connection: either paste a full ODBC `connection_string`, or fill in `server`, `database` and `username`. Every `CHANGE-ME` value must be replaced; the script stops if any are left.
2. Set `authentication` to `sql` (SQL login) or `windows` (the account running the script).
3. Check `driver` matches an installed ODBC driver.
4. **Don't put the password in the file.** Set it in the environment variable named by `password_env` (default `SW_DB_PASS`), or let the script prompt you.

```bash
# Linux / Git Bash
read -rs SW_DB_PASS && export SW_DB_PASS
```

```powershell
# Windows PowerShell
$env:SW_DB_PASS = Read-Host -AsSecureString | ConvertFrom-SecureString -AsPlainText   # PowerShell 7
```

## Usage

```bash
python3 solarwinds-export.py --check   # test the connection and queries, write nothing
python3 solarwinds-export.py           # write the lists
python3 solarwinds-export.py -c other-site.json
```

Then feed the lists to the scripts:

```bash
./cisco-nxos-pre-change.sh -f solarwinds-lists/nxos-switches.txt
./cisco-ios-pre-change.sh  -f solarwinds-lists/ios-switches.txt
./wlc-ap-inventory.sh      -f solarwinds-lists/wlc-controllers.txt
```

## How devices are sorted

The `lists` section of `config.json` decides which file each node goes into. Each node goes into the **first** list whose `vendor` and `match` patterns fit its SolarWinds Vendor, MachineType and IOSImage. The defaults:

1. **wlc-controllers.txt**: Cisco, and "9800", "C98xx", "Wireless LAN Controller" or "WLC"
2. **nxos-switches.txt**: Cisco, and "Nexus", "N3K/N5K/N7K/N9K" or "NX-OS"
3. **ios-switches.txt**: any other Cisco
4. **f5-bigip.txt**: vendor F5

Anything else appears only in `nodes.csv`. Unmanaged nodes are skipped. Nodes that are down are written as comments, so a pre-change run doesn't stall on them (`output.include_down_nodes`).

Check `nodes.csv` after the first run. If devices land in the wrong list, adjust the patterns in `config.json`.

## The queries

The SQL is in `config.json` (`queries`), against the Orion views `dbo.Nodes` and `dbo.Interfaces`. If your Orion version names a column differently, change the column name before `AS` and keep the alias. The script only accepts a single `SELECT`, and connects with `ApplicationIntent=ReadOnly`.

## Security

- Read-only: SELECT only, read-only session. Use a `db_datareader` login.
- The password is never written to disk or to the output.
- Encryption is on by default. Only set `trust_server_certificate` to `true` for a self-signed SQL certificate.
- The output lists your network devices; keep it somewhere access-controlled.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Lists written (or `--check` passed) |
| 1 | Config problem, can't connect, login failed, or a query failed |
| 2 | Invalid command-line options |

## Related projects

See [`project.json`](project.json) for how this fits with the other network tools.
