#!/usr/bin/env python3
"""
solarwinds-export.py

Read the node and interface lists straight from the SolarWinds Orion MSSQL
database and write host-list files for the network check scripts:

  nxos-switches.txt     Cisco Nexus / NX-OS       -> cisco-nxos-pre-change.sh -f
  ios-switches.txt      other Cisco IOS / IOS-XE  -> cisco-ios-pre-change.sh -f
  wlc-controllers.txt   Catalyst 9800 controllers -> wlc-ap-inventory.sh -f
  f5-bigip.txt          F5 BIG-IP
  nodes.csv             every node read, with the list it was put in
  interfaces.csv        every interface on those nodes

All settings (database connection, output, list rules, queries) are in
config.json in the same folder as this script. Host files use the scripts'
format: one host per line, "#" comments.

Usage:
  python3 solarwinds-export.py              use config.json next to the script
  python3 solarwinds-export.py -c other.json
  python3 solarwinds-export.py --check      test the connection and queries only

The SQL password comes from the environment variable named in config.json
(database.password_env), or is prompted for. It is never written to disk.
Only SELECT queries run, on a read-only (ApplicationIntent=ReadOnly) session.

Needs Python 3.6+, pyodbc (pip install pyodbc) and a Microsoft ODBC Driver
for SQL Server.

Exit codes: 0 done, 1 error (config, connection, login, query), 2 bad options.
"""

import argparse
import csv
import getpass
import json
import os
import re
import sys
from datetime import datetime

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

OPER = {1: "up", 2: "down", 3: "testing", 4: "unknown", 5: "dormant",
        6: "notPresent", 7: "lowerLayerDown"}


def fail(msg):
    sys.exit("ERROR: " + msg)


def load_config(path):
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
    except FileNotFoundError:
        fail("config file not found: %s (it must be in the same folder as the script, "
             "or pass -c <file>)" % path)
    except json.JSONDecodeError as e:
        fail("config file %s is not valid JSON: line %d, column %d: %s"
             % (path, e.lineno, e.colno, e.msg))

    db = cfg.get("database", {})
    if not db.get("connection_string"):
        todo = [k for k in ("server", "database", "username")
                if "CHANGE-ME" in str(db.get(k, "CHANGE-ME"))
                and not (k == "username" and db.get("authentication") == "windows")]
        if todo:
            fail("config.json still has placeholder values for database.%s. "
                 "Fill them in, or set database.connection_string." % ", database.".join(todo))

    for name, q in cfg.get("queries", {}).items():
        if name.startswith("_"):
            continue
        if not re.match(r"^\s*SELECT\b", q, re.I) or re.search(
                r"\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|CREATE|EXEC|EXECUTE|TRUNCATE|GRANT)\b", q, re.I):
            fail("queries.%s must be a single read-only SELECT statement" % name)
    return cfg


def connection_string(db):
    if db.get("connection_string"):
        cs = db["connection_string"]
        has_pwd = re.search(r"\bPWD\s*=", cs, re.I)
        windows = re.search(r"Trusted_Connection\s*=\s*yes", cs, re.I)
        if not has_pwd and not windows:
            cs = cs.rstrip(";") + ";PWD={%s}" % password(db)
        if not re.search(r"ApplicationIntent", cs, re.I):
            cs += ";ApplicationIntent=ReadOnly"
        return cs

    parts = [
        "DRIVER={%s}" % db.get("driver", "ODBC Driver 18 for SQL Server"),
        "SERVER=%s" % db["server"],
        "DATABASE=%s" % db["database"],
        "Encrypt=%s" % ("yes" if db.get("encrypt", True) else "no"),
        "TrustServerCertificate=%s" % ("yes" if db.get("trust_server_certificate") else "no"),
        "ApplicationIntent=ReadOnly",
    ]
    if db.get("authentication", "sql") == "windows":
        parts.append("Trusted_Connection=yes")
    else:
        parts.append("UID=%s" % db["username"])
        parts.append("PWD={%s}" % password(db))
    return ";".join(parts)


def password(db):
    env = db.get("password_env", "SW_DB_PASS")
    pw = os.environ.get(env)
    if pw is None:
        pw = getpass.getpass("SQL password for %s (or set %s): " % (db.get("username", "?"), env))
    return pw.replace("}", "}}")   # escape for ODBC {...} quoting


def connect(cfg):
    try:
        import pyodbc
    except ImportError:
        fail("pyodbc is not installed. Run: python3 -m pip install pyodbc")
    db = cfg["database"]
    try:
        conn = pyodbc.connect(connection_string(db), timeout=int(db.get("timeout_seconds", 30)),
                              readonly=True)
    except pyodbc.Error as e:
        msg = str(e)
        hint = ""
        if "IM002" in msg or "Data source name not found" in msg:
            hint = (" The ODBC driver named in config.json (database.driver) is not installed. "
                    "Installed drivers: %s" % (", ".join(pyodbc.drivers()) or "none"))
        elif "18456" in msg:
            hint = " Login failed: check the username and password."
        elif "certificate" in msg.lower():
            hint = " TLS certificate problem: see database.trust_server_certificate in config.json."
        fail("cannot connect to SQL Server: %s%s" % (msg, hint))
    return conn


def rows(conn, sql):
    import pyodbc
    try:
        cur = conn.cursor()
        cur.execute(sql)
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    except pyodbc.Error as e:
        fail("query failed: %s\nQuery: %s\nIf a column name is wrong for your Orion "
             "version, fix it in config.json (queries)." % (e, sql))


def clean(v):
    return "" if v is None else str(v).strip()


def main():
    ap = argparse.ArgumentParser(description="Export SolarWinds nodes and interfaces from the "
                                             "Orion MSSQL database into host lists.")
    ap.add_argument("-c", "--config", default=os.path.join(SCRIPT_DIR, "config.json"),
                    help="config file (default: config.json next to the script)")
    ap.add_argument("--check", action="store_true",
                    help="connect and run the queries, but write nothing")
    a = ap.parse_args()

    cfg = load_config(a.config)
    out_cfg = cfg.get("output", {})
    lists = [l for l in cfg.get("lists", []) if l.get("file")]
    queries = cfg.get("queries", {})
    host_field = out_cfg.get("host_field", "dns")
    include_down = bool(out_cfg.get("include_down_nodes", False))
    out_dir = out_cfg.get("directory", "./solarwinds-lists")
    db = cfg["database"]
    source = db.get("server") or "connection string"

    print("Connecting to %s / %s ..." % (source, db.get("database", "")))
    conn = connect(cfg)

    raw_nodes = rows(conn, queries["nodes"])
    raw_ifs = rows(conn, queries["interfaces"]) if out_cfg.get("export_interfaces", True) else []
    conn.close()

    if a.check:
        print("Connection OK. %d node(s), %d interface(s) readable. Nothing written (--check)."
              % (len(raw_nodes), len(raw_ifs)))
        return

    nodes = []
    for r in raw_nodes:
        n = {k: clean(r.get(k)) for k in
             ("NodeID", "Caption", "DNS", "SysName", "IPAddress", "Vendor",
              "MachineType", "IOSImage", "IOSVersion", "Status", "StatusDescription")}
        if host_field == "ip":
            n["Host"] = n["IPAddress"]
        elif host_field == "caption":
            n["Host"] = n["Caption"] or n["IPAddress"]
        else:
            n["Host"] = n["DNS"] or n["Caption"] or n["IPAddress"]
        n["Down"] = n["Status"] == "2"
        n["List"] = ""
        text = n["MachineType"] + " " + n["IOSImage"]
        for l in lists:
            if (re.search(l.get("vendor") or ".", n["Vendor"], re.I)
                    and re.search(l.get("match") or ".?", text, re.I)):
                n["List"] = l["file"]
                break
        nodes.append(n)

    os.makedirs(out_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for l in lists:
        members = [n for n in nodes if n["List"] == l["file"]]
        listed = [n for n in members if include_down or not n["Down"]]
        skipped = [n for n in members if n not in listed]
        with open(os.path.join(out_dir, l["file"]), "w", newline="\n") as f:
            f.write("# %s\n# From SolarWinds database %s on %s\n# %d host(s)\n"
                    % (l.get("title", l["file"]), source, stamp, len(listed)))
            for n in listed:
                f.write("%s\n" % n["Host"])
            if skipped:
                f.write("\n# Down in SolarWinds, left out (output.include_down_nodes = false):\n")
                for n in skipped:
                    f.write("# %s\n" % n["Host"])
        print("  %-22s %5d host(s)%s" % (l["file"], len(listed),
              ("  (%d down, left out)" % len(skipped)) if skipped else ""))

    cols = ["NodeID", "Caption", "Host", "DNS", "SysName", "IPAddress", "Vendor",
            "MachineType", "IOSImage", "IOSVersion", "StatusDescription", "List"]
    with open(os.path.join(out_dir, "nodes.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(nodes)
    print("  %-22s %5d node(s), %d not in any list"
          % ("nodes.csv", len(nodes), sum(1 for n in nodes if not n["List"])))

    if out_cfg.get("export_interfaces", True):
        by_id = {n["NodeID"]: n for n in nodes}
        count = 0
        with open(os.path.join(out_dir, "interfaces.csv"), "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Node", "Host", "List", "InterfaceID", "Name", "Caption",
                        "Type", "OperStatus", "AdminStatus", "SpeedMbps"])
            for r in raw_ifs:
                n = by_id.get(clean(r.get("NodeID")))
                if not n:
                    continue  # interface on an unmanaged node
                speed = r.get("Speed")
                try:
                    speed = int(float(speed) / 1e6)
                except (TypeError, ValueError):
                    speed = ""
                oper, admin = r.get("OperStatus"), r.get("AdminStatus")
                w.writerow([n["Caption"], n["Host"], n["List"], clean(r.get("InterfaceID")),
                            clean(r.get("Name")), clean(r.get("Caption")), clean(r.get("Type")),
                            OPER.get(oper, clean(oper)), OPER.get(admin, clean(admin)), speed])
                count += 1
        print("  %-22s %5d interface(s)" % ("interfaces.csv", count))

    print("Done. Lists in %s" % os.path.abspath(out_dir))


if __name__ == "__main__":
    main()
