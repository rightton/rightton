"""The ``rightton`` command: everything the web app does, from a terminal or an AI agent.

Every subcommand is a thin wrapper over ``rightton.api`` (the same functions the web
app calls), so the command line, the app and Python scripts give the same answers.
No load math lives here.

Conventions, meant to be easy for programs as well as people:

* ``--json`` prints one JSON document on stdout; without it, readable text.
* Results go to stdout; problems and notes go to stderr.
* Exit codes: 0 = done (warnings allowed), 1 = the house file has problems (it is
  not valid, or cannot be calculated), 2 = usage error (bad arguments, file not found,
  unknown id).
* Never waits for input. A house file argument of ``-`` reads the file from stdin
  (JSON or YAML).

See docs/CLI.md.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

from . import api, data, housefile, hpxml_export
from .housefile import HouseFileError

NOTICE = ("A homeowner planning estimate, not a design for permits or rebates. Where those require an "
          "ACCA-approved load calculation, a contractor must provide one. An open-source alternative to Manual J "
          "load calculation software, for informational purposes only; not affiliated with or approved by ACCA. "
          "Manual J is a registered trademark of ACCA.")

OK, HOUSE_PROBLEM, USAGE = 0, 1, 2


class UsageError(Exception):
    """Bad arguments, a missing file or an unknown id (exit code 2)."""


# --- helpers -------------------------------------------------------------------------------

def _read_house(path: str) -> dict:
    """The house file at path ('-' = stdin). Unreadable path -> UsageError; unparsable text -> HouseFileError."""
    if path == "-":
        text = sys.stdin.read()
        fmt = "json" if text.lstrip().startswith("{") else "yaml"
        return housefile.loads(text, fmt)
    p = Path(path)
    if not p.is_file():
        raise UsageError(f"No such file: {path}")
    return housefile.load(p)


def _emit(obj) -> None:
    sys.stdout.write(json.dumps(obj, indent=2) + "\n")


def _err(text: str) -> None:
    print(text, file=sys.stderr)


def _n(value, digits: int = 0) -> str:
    return "-" if value is None else f"{value:,.{digits}f}"


def _v(value) -> str:
    return "-" if value is None else f"{value:g}" if isinstance(value, (int, float)) else str(value)


def _issues_text(issues: list[dict]) -> None:
    for i in issues:
        where = f"{i['where']}: " if i.get("where") else ""
        _err(f"{i['level'].upper()}: {where}{i['message']}")


def _scenario_ids(house: dict) -> list[str]:
    return [s["id"] for s in housefile.plain(house).get("scenarios", [])]


def _check_scenario(house: dict, scenario: Optional[str]) -> None:
    if scenario and scenario not in _scenario_ids(house):
        known = ", ".join(_scenario_ids(house)) or "none"
        raise UsageError(f'No scenario "{scenario}" in this house file. Scenarios: {known}.')


def _loads_text(title: str, b: dict) -> list[str]:
    return [f"{title}",
            f"  Heating load          {_n(b['heating_btuh']):>9} Btu/h",
            f"  Cooling load, total   {_n(b['cooling_total_btuh']):>9} Btu/h  ({b['cooling_tons']:.2f} tons)",
            f"    sensible            {_n(b['cooling_sensible_btuh']):>9} Btu/h",
            f"    latent (moisture)   {_n(b['cooling_latent_btuh']):>9} Btu/h"]


def _assumed_text(assumed: list[dict]) -> list[str]:
    """One line per default and value; repeated uses (e.g. every wall using one assembly) are counted, not repeated."""
    groups: dict[tuple, list[str]] = {}
    for a in assumed:
        groups.setdefault((a["name"], json.dumps(a["value"]), a["unit"]), []).append(a["applies_to"])
    lines = []
    for (name, value, unit), where in groups.items():
        places = list(dict.fromkeys(where))
        shown = ", ".join(places[:3]) + (f" and {len(places) - 3} more" if len(places) > 3 else "")
        times = f" x{len(where)}" if len(where) > len(places) else ""
        lines.append(f"  {name} = {json.loads(value)} {unit} ({shown}){times}")
    return lines


def _components_text(b: dict, top: int = 6) -> list[str]:
    lines = []
    for key, label in (("heating_components", "Largest heating parts"),
                       ("cooling_sensible_components", "Largest cooling parts (sensible)")):
        parts = sorted(b[key], key=lambda c: -abs(c["btuh"]))[:top]
        lines.append(f"  {label}: " + ", ".join(f"{c['label']} {_n(c['btuh'])}" for c in parts))
    return lines


# --- subcommands ---------------------------------------------------------------------------

def cmd_validate(args) -> int:
    house = _read_house(args.house)
    out = api.validate(house)
    if args.json:
        _emit({**out, "summary": api.validator.summary(house)})
    else:
        _issues_text(out["issues"])
        errors = sum(i["level"] == "error" for i in out["issues"])
        warnings = len(out["issues"]) - errors
        if errors:
            print(f"NOT valid: {errors} error(s), {warnings} warning(s). Fix the errors above and run validate again.")
        else:
            print(f"Valid ({api.validator.summary(house)}), {warnings} warning(s).")
    return OK if out["valid"] else HOUSE_PROBLEM


def cmd_calculate(args) -> int:
    house = _read_house(args.house)
    _check_scenario(house, args.scenario)
    out = api.calculate(house)
    if args.scenario:
        out["scenarios"] = [s for s in out["scenarios"] if s["id"] == args.scenario]
    if args.json:
        _emit({"notice": NOTICE, **out})
        return OK if out["valid"] else HOUSE_PROBLEM
    _issues_text(out["issues"])
    if not out["valid"]:
        print("The house cannot be calculated: fix the errors above (run `rightton validate` for the full list).")
        return HOUSE_PROBLEM
    base = out["baseline"]
    b = base["building"]
    d = base["design"]
    area = sum(r["floor_area_ft2"] for r in housefile.plain(house).get("rooms", []) if "floor_area_ft2" in r)
    lines = [f"Conditioned floor area of the rooms: {_n(area)} ft2 (check it against the house's known floor area)",
             f"Design conditions: {d['heating_outdoor_temp_f']:.1f} F outdoors / {d['heating_setpoint_f']:.0f} F indoors "
             f"(heating), {d['cooling_outdoor_temp_f']:.1f} F / {d['cooling_setpoint_f']:.0f} F (cooling)", ""]
    shown = out["scenarios"] if args.scenario else []
    if not shown:
        lines += _loads_text("Whole house", b) + _components_text(b)
        s = base["sizing"]
        lines += ["", f"Cooling equipment: {_n(s['cooling_capacity_min_btuh'])} to {_n(s['cooling_capacity_max_btuh'])} "
                      f"Btu/h total capacity; heating output at least {_n(s['heating_capacity_min_btuh'])} Btu/h.", "",
                  "Rooms (heating / cooling sensible, Btu/h):"]
        w = min(max([len(r["name"]) for r in base["rooms"]] + [10]), 40)
        lines += [f"  {r['name'][:w]:<{w}} {_n(r['heating_btuh']):>8} / {_n(r['cooling_sensible_btuh']):>8}"
                  for r in base["rooms"]]
        for a in base["airflow"]:
            lines += ["", f"Airflow for system {a['system']}: heating {_n(a['heating_cfm'])} cfm, "
                          f"cooling {_n(a['cooling_cfm'])} cfm"]
            lines += [f"  {r['name'][:w]:<{w}} {_n(r['heating_cfm']):>8} / {_n(r['cooling_cfm']):>8} cfm" for r in a["rooms"]]
            if a["rooms_without_register"]:
                lines.append("  No supply register: " + ", ".join(r["name"] for r in a["rooms_without_register"]))
        if out["scenarios"]:
            lines += ["", "Scenarios: " + ", ".join(s["id"] for s in out["scenarios"])
                      + " (see `rightton compare`, or `calculate --scenario ID`)."]
    for s in shown:
        if "error" in s:
            lines.append(f"Scenario {s['id']} could not be calculated: {s['error']}")
            continue
        lines += _loads_text(f"Scenario: {s['name']}", s["result"]["building"]) + _components_text(s["result"]["building"])
    shown_ok = [s for s in shown if "result" in s]
    assumed = shown_ok[0]["result"]["defaults_used"] if shown_ok else base["defaults_used"]
    if assumed:
        lines += ["", f"Assumed values ({len(assumed)} RightTon defaults; replace them with measured or known values "
                      "where you have them):"]
        lines += _assumed_text(assumed)
    lines += ["", NOTICE]
    print("\n".join(lines))
    return OK


def cmd_compare(args) -> int:
    house = _read_house(args.house)
    out = api.calculate(house)
    if not out["valid"]:
        if args.json:
            _emit({"notice": NOTICE, "valid": False, "issues": out["issues"], "rows": []})
        else:
            _issues_text(out["issues"])
            print("The house cannot be calculated: fix the errors above.")
        return HOUSE_PROBLEM
    keys = ("heating_btuh", "cooling_sensible_btuh", "cooling_latent_btuh", "cooling_total_btuh", "cooling_tons")
    base = {k: out["baseline"]["building"][k] for k in keys}
    rows = [{"id": None, "name": "Baseline", **base}]
    for s in out["scenarios"]:
        if "error" in s:
            rows.append({"id": s["id"], "name": s["name"], "error": s["error"]})
            continue
        r = {k: s["result"]["building"][k] for k in keys}
        rows.append({"id": s["id"], "name": s["name"], "cost_usd": s.get("cost_usd"), **r,
                     **{f"change_{k}": round(r[k] - base[k], 3 if k == "cooling_tons" else 1) for k in keys}})
    if args.json:
        _emit({"notice": NOTICE, "valid": True, "issues": out["issues"], "rows": rows})
        return OK
    _issues_text([i for i in out["issues"] if i["level"] == "error"])
    if len(rows) == 1:
        print("This house file has no scenarios. Add them under `scenarios` (see `rightton guide --format`).")
    w = min(max(len(r["name"]) for r in rows), 48)
    print(f"{'':<{w}} {'Heating':>9} {'Change':>8}   {'Cooling':>9} {'Change':>8}   {'Tons':>5}")
    for r in rows:
        if "error" in r:
            print(f"{r['name'][:w]:<{w}} could not be calculated: {r['error']}")
            continue
        hc = f"{r['change_heating_btuh']:+,.0f}" if r["id"] else ""
        cc = f"{r['change_cooling_total_btuh']:+,.0f}" if r["id"] else ""
        print(f"{r['name'][:w]:<{w}} {_n(r['heating_btuh']):>9} {hc:>8}   {_n(r['cooling_total_btuh']):>9} {cc:>8}   "
              f"{r['cooling_tons']:>5.2f}")
    print("\nLoads in Btu/h at design conditions; cooling is total (sensible + latent).\n\n" + NOTICE)
    return OK


def cmd_ranges(args) -> int:
    house = _read_house(args.house)
    _check_scenario(house, args.scenario)
    check = api.validate(house)
    if not check["valid"]:
        if args.json:
            _emit({"valid": False, "issues": check["issues"]})
        else:
            _issues_text(check["issues"])
        return HOUSE_PROBLEM
    out = api.scenario_sensitivity({"house": house, "scenario": args.scenario}) if args.scenario else api.sensitivity(house)
    if args.json:
        _emit({"notice": NOTICE, **out})
        return OK
    c = out["combined"]["building"]
    print("Likely range of the loads, from inputs that were not measured:")
    for key, label in (("heating_btuh", "Heating"), ("cooling_total_btuh", "Cooling, total")):
        print(f"  {label:<15} {_n(c[key]['low'])} to {_n(c[key]['high'])} Btu/h (calculated {_n(c[key]['base'])})")
    print("\nInputs that matter most (move them to measured values to narrow the range):")
    for item in out["items"][:args.top]:
        tested = " to ".join(_v(x) for x in (item["low"], item["high"]) if x is not None)
        print(f"  {item['where']}: {item['field']} = {_v(item['value'])} (tested {tested}): "
              f"up to {_n(item['impact_btuh'])} Btu/h")
    print(f"\n{out['method']}\n\n{NOTICE}")
    return OK


def cmd_location(args) -> int:
    house = _read_house(args.house)
    out = api.location(house)
    if args.json:
        _emit(out)
        return HOUSE_PROBLEM if out.get("error") else OK
    src = out["source"]
    print(f"Weather source: {src['kind']}" + (f" ({src['name']})" if src.get("name") else ""))
    for f in out["fields"]:
        v = f["value"]
        v = f"{v:.5g}" if isinstance(v, float) else v
        value = "missing" if v is None else f"{v} {f['unit']}".strip()
        extra = f"; {f['note']}" if f.get("note") else ""
        print(f"  {f['key']:<36} {value:<16} from {f['origin']}{extra}")
    if out.get("error"):
        _err(f"ERROR: {out['error']}")
        return HOUSE_PROBLEM
    return OK


def cmd_export_hpxml(args) -> int:
    house = _read_house(args.house)
    _check_scenario(house, args.scenario)
    check = api.validate(house)
    if not check["valid"]:
        if args.json:
            _emit({"valid": False, "issues": check["issues"]})
        else:
            _issues_text(check["issues"])
            _err("The house has errors, so it cannot be exported. Fix them first.")
        return HOUSE_PROBLEM
    text, notes = hpxml_export.export(house, args.scenario)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    if args.json:
        _emit({"written": args.output, "notes": notes} if args.output else {"hpxml": text, "notes": notes})
    else:
        if not args.output:
            sys.stdout.write(text)
        else:
            print(f"Wrote {args.output}")
        for n in notes:
            _err(f"note: {n}")
    return OK


def _filtered(items, search: Optional[str], *fields):
    if not search:
        return items
    words = " ".join(search).lower().split()
    return [x for x in items if all(any(w in str(x.get(f, "")).lower() for f in fields) for w in words)]


def cmd_stations(args) -> int:
    stations = [{"id": sid, "name": s["city"], "state": s.get("state", ""), "latitude_deg": s["latitude_deg"],
                 "heating_design_f": s["heating_drybulb_f"], "cooling_design_f": s["cooling_drybulb_f"]}
                for sid, s in data.weather_stations().items()]
    found = _filtered(stations, args.search, "id", "name", "state")
    if args.json:
        _emit(found)
    else:
        for s in found[:args.limit]:
            print(f"{s['id']}  {s['name']}, {s['state']}  (heating {s['heating_design_f']} F, cooling {s['cooling_design_f']} F)")
        if len(found) > args.limit:
            print(f"... {len(found) - args.limit} more; narrow the search or raise --limit.")
        if not found:
            print("No station matches. Search by city, state or WMO id.")
    return OK


def cmd_presets(args) -> int:
    presets = []
    for p in data.assembly_presets():
        if args.type and p["type"] != args.type:
            continue
        r = api.assembly(p)
        presets.append({"id": p["id"], "name": p["name"], "type": p["type"], "r_value": r.get("r_value"),
                        "notes": p.get("notes", "")})
    found = _filtered(presets, args.search, "id", "name", "notes")
    if args.json:
        _emit(found)
    else:
        for p in found:
            print(f"{p['id']:<36} {p['type']:<8} R-{p['r_value']:<5} {p['name']}")
        if not found:
            print("No ready-made assembly matches (the list is short so far). Build the assembly from layers instead: "
                  "see `rightton materials` and `rightton guide`.")
        print("\nCopy a preset into the house file's `assemblies` with `from_preset` set to its id (see `rightton guide --format`).")
    return OK


def cmd_materials(args) -> int:
    cats = data.material_categories()
    mats = [m for m in data.materials().values() if not args.category or m["category"] == args.category]
    found = _filtered(mats, args.search, "id", "name", "use")
    if args.json:
        _emit(found)
    else:
        for m in found:
            r = m.get("r_per_inch_hr_ft2_f_btu_in")
            print(f"{m['id']:<34} {('R-' + str(r) + '/in') if r is not None else '':<12} {m['name']} "
                  f"[{cats.get(m['category'], m['category'])}]")
    return OK


def cmd_glazing(args) -> int:
    found = _filtered(list(data.glazing().values()), args.search, "id", "name")
    if args.json:
        _emit(found)
    else:
        for g in found:
            print(f"{g['id']:<34} U {g['u_factor_btu_hr_ft2_f']:<5} SHGC {g['shgc']:<5} {g['name']}")
    return OK


def cmd_schema(args) -> int:
    _emit(data.schema())
    return OK


def cmd_guide(args) -> int:
    name = "CLI.md" if args.cli else "FORMAT.md" if args.format else "FORMAT-GUIDE-FOR-LLMS.md"
    path = data._REPO / "docs" / name
    if not path.exists():
        raise UsageError(f"{path.name} is not available in this installation; see the RightTon repository's docs/ folder.")
    text = path.read_text(encoding="utf-8")
    if args.no_stations:
        start, end = "<!-- BEGIN GENERATED: stations-compact -->", "<!-- END GENERATED: stations-compact -->"
        if start in text and end in text:
            text = (text[:text.index(start)] + "(Station list left out: find ids with `rightton stations WORDS`.)\n"
                    + text[text.index(end) + len(end):])
    sys.stdout.write(text)
    return OK


# --- entry point ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="rightton",
        description="RightTon: residential heating and cooling loads from a house file (.rtn.json or .rtn.yaml). "
                    "Exit codes: 0 done, 1 problems in the house file, 2 usage error. See docs/CLI.md.")
    sub = p.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(name, func, help_text, house=True, scenario=False):
        sp = sub.add_parser(name, help=help_text, description=help_text)
        if house:
            sp.add_argument("house", help="house file (.rtn.json or .rtn.yaml), or - to read it from stdin")
        if scenario:
            sp.add_argument("--scenario", metavar="ID", help="use this scenario instead of the baseline")
        sp.add_argument("--json", action="store_true", help="print one JSON document")
        sp.set_defaults(func=func)
        return sp

    add("validate", cmd_validate, "Check a house file; lists every problem with where it is and how to fix it.")
    add("calculate", cmd_calculate, "Heating and cooling loads, by room, with equipment sizing and airflow.", scenario=True)
    add("compare", cmd_compare, "Baseline and every scenario side by side, with the change in each load.")
    sp = add("ranges", cmd_ranges, "Likely load range from unmeasured inputs, and which inputs matter most "
                                   "(recalculates the house twice per unmeasured input).", scenario=True)
    sp.add_argument("--top", type=int, default=10, help="how many inputs to list (text output)")
    add("location", cmd_location, "Design conditions the calculation uses, and where each value comes from.")
    sp = add("export-hpxml", cmd_export_hpxml, "Write the house as HPXML for OpenStudio-HPXML and other tools; notes "
                                               "on what HPXML cannot carry go to stderr (or into the JSON).", scenario=True)
    sp.add_argument("-o", "--output", metavar="FILE", help="write the HPXML here instead of stdout")
    sp = add("stations", cmd_stations, "Find a weather station id for location.weather_station_id.", house=False)
    sp.add_argument("search", nargs="*", help="words to match in city, state or id, e.g. 'denver co'")
    sp.add_argument("--limit", type=int, default=25, help="how many to list (text output)")
    sp = add("presets", cmd_presets, "Ready-made assemblies with their R-values (a short list so far).", house=False)
    sp.add_argument("search", nargs="*", help="words to match")
    sp.add_argument("--type", choices=["wall", "roof", "ceiling", "floor"])
    sp = add("materials", cmd_materials, "Materials for assembly layers, with R per inch and sources.", house=False)
    sp.add_argument("search", nargs="*", help="words to match")
    sp.add_argument("--category", choices=list(data.material_categories()))
    sp = add("glazing", cmd_glazing, "Window and skylight glazing presets (U-factor, SHGC).", house=False)
    sp.add_argument("search", nargs="*", help="words to match")
    sp = sub.add_parser("schema", help="Print the house file JSON Schema.")
    sp.set_defaults(func=cmd_schema)
    sp = sub.add_parser("guide", help="Print the guide to writing house files (or, with --cli, the CLI guide; with "
                                      "--format, the full format reference).")
    which = sp.add_mutually_exclusive_group()
    which.add_argument("--cli", action="store_true", help="print docs/CLI.md instead")
    which.add_argument("--format", action="store_true", help="print docs/FORMAT.md, the full format reference")
    sp.add_argument("--no-stations", action="store_true",
                    help="leave out the weather station list (about 40 KB); use `rightton stations` instead")
    sp.set_defaults(func=cmd_guide)
    return p


def main(argv=None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:  # argparse: --help exits 0, bad arguments exit 2
        return int(e.code or 0)
    try:
        return args.func(args)
    except UsageError as e:
        _err(f"ERROR: {e}")
        return USAGE
    except HouseFileError as e:
        if getattr(args, "json", False):
            _emit({"valid": False, "issues": [{"level": "error", "where": "", "message": str(e)}]})
        else:
            _err(f"ERROR: {e}")
        return HOUSE_PROBLEM
    except BrokenPipeError:  # output piped into head etc.
        return OK


if __name__ == "__main__":
    sys.exit(main())
