"""The rightton command: exit codes, JSON output and that it reports what rightton.api calculates."""

import io
import json
import subprocess
import sys
from pathlib import Path

from conftest import approx
from rightton import api, cli, housefile

ROOT = Path(__file__).resolve().parents[2]
EXAMPLES = ROOT / "examples"
NREL = str(EXAMPLES / "nrel-base-house.rtn.json")
OLD = str(EXAMPLES / "old-house.rtn.yaml")


def run(capsys, *argv):
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def run_json(capsys, *argv):
    code, out, err = run(capsys, *argv, "--json")
    return code, json.loads(out)


def test_validate_valid_file(capsys):
    code, out, _ = run(capsys, "validate", NREL)
    assert code == 0 and out.startswith("Valid")
    code, doc = run_json(capsys, "validate", NREL)
    assert code == 0 and doc["valid"] is True and doc["issues"] == []


def test_validate_reports_errors_with_exit_code_1(capsys, tmp_path):
    house = json.loads(Path(NREL).read_text())
    house["rooms"][0]["floor_area_ft2"] = "big"
    bad = tmp_path / "bad.rtn.json"
    bad.write_text(json.dumps(house))
    code, out, err = run(capsys, "validate", str(bad))
    assert code == 1 and "NOT valid" in out and "floor_area_ft2" in err
    code, doc = run_json(capsys, "validate", str(bad))
    assert code == 1 and doc["valid"] is False and doc["issues"][0]["level"] == "error"


def test_usage_errors_exit_2(capsys):
    assert run(capsys, "calculate", "no-such-file.json")[0] == 2
    assert run(capsys, "calculate", OLD, "--scenario", "no-such-scenario")[0] == 2
    assert run(capsys, "no-such-command")[0] == 2


def test_unparsable_file_exits_1(capsys, tmp_path):
    bad = tmp_path / "broken.rtn.json"
    bad.write_text("{not json")
    code, doc = run_json(capsys, "validate", str(bad))
    assert code == 1 and "not valid JSON" in doc["issues"][0]["message"]


def test_calculate_json_is_the_api_result_plus_notice(capsys):
    code, doc = run_json(capsys, "calculate", NREL)
    assert code == 0
    # Reference engine for NREL's base house: 41,543 / 27,993 / 265 Btu/h
    b = doc["baseline"]["building"]
    assert (round(b["heating_btuh"]), round(b["cooling_sensible_btuh"]), round(b["cooling_latent_btuh"])) == (41543, 27993, 265)
    assert doc["baseline"] == api.calculate(housefile.load(NREL))["baseline"]
    assert "not a design for permits" in doc["notice"]


def test_calculate_text_lists_assumed_values_and_notice(capsys):
    code, out, _ = run(capsys, "calculate", OLD)
    assert code == 0
    assert "Heating load" in out and "Assumed values" in out and "heating_setpoint_f = 70.0 F" in out
    assert "not a design for permits" in out


def test_calculate_one_scenario(capsys):
    code, doc = run_json(capsys, "calculate", OLD, "--scenario", "air-seal")
    assert code == 0 and [s["id"] for s in doc["scenarios"]] == ["air-seal"]
    code, out, _ = run(capsys, "calculate", OLD, "--scenario", "air-seal")
    assert "Scenario: Air seal to 9 ACH50" in out


def test_compare_changes_are_scenario_minus_baseline(capsys):
    code, doc = run_json(capsys, "compare", OLD)
    assert code == 0
    base, rows = doc["rows"][0], doc["rows"][1:]
    assert base["name"] == "Baseline" and len(rows) == 5
    for r in rows:
        assert r["change_heating_btuh"] == approx(r["heating_btuh"] - base["heating_btuh"], abs_=0.1)
        assert r["change_cooling_total_btuh"] == approx(r["cooling_total_btuh"] - base["cooling_total_btuh"], abs_=0.1)


def test_house_from_stdin(capsys, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO(Path(OLD).read_text()))
    code, doc = run_json(capsys, "calculate", "-")
    assert code == 0 and doc["valid"] is True


def test_ranges_json(capsys):
    code, doc = run_json(capsys, "ranges", OLD)
    c = doc["combined"]["building"]["heating_btuh"]
    assert code == 0 and c["low"] < c["base"] < c["high"] and doc["items"]


def test_location_json(capsys):
    code, doc = run_json(capsys, "location", OLD)
    assert code == 0 and doc["source"]["kind"] == "station"


def test_export_hpxml_to_file(capsys, tmp_path):
    out = tmp_path / "old.xml"
    code, doc = run_json(capsys, "export-hpxml", OLD, "-o", str(out))
    assert code == 0 and doc["written"] == str(out) and doc["notes"]
    assert out.read_text().startswith("<?xml")
    code, text, err = run(capsys, "export-hpxml", OLD)
    assert text.startswith("<?xml") and "note:" in err


def test_lookups(capsys):
    code, doc = run_json(capsys, "stations", "denver", "co")
    assert code == 0 and "725650" in [s["id"] for s in doc]
    code, doc = run_json(capsys, "presets", "--type", "wall")
    assert doc and all(p["type"] == "wall" and p["r_value"] > 0 for p in doc)
    code, doc = run_json(capsys, "materials", "cellulose")
    assert {m["id"] for m in doc} >= {"cellulose_dense_pack"}
    code, doc = run_json(capsys, "glazing", "double")
    assert doc and all("ouble" in g["name"] for g in doc)


def test_schema_and_guides(capsys):
    code, out, _ = run(capsys, "schema")
    assert code == 0 and "properties" in json.loads(out)
    code, out, _ = run(capsys, "guide")
    assert code == 0 and out.startswith("# How to write a RightTon house file")
    code, out, _ = run(capsys, "guide", "--cli")
    assert code == 0 and "Exit codes" in out


def test_python_dash_m_passes_the_exit_code():
    core = ROOT / "core"
    ok = subprocess.run([sys.executable, "-m", "rightton", "validate", NREL], cwd=core, capture_output=True, text=True)
    missing = subprocess.run([sys.executable, "-m", "rightton", "validate", "nope.json"], cwd=core, capture_output=True,
                             text=True)
    assert ok.returncode == 0 and missing.returncode == 2 and "No such file" in missing.stderr


def _house_without_duct_leakage():
    house = json.loads(Path(NREL).read_text())
    for d in house["air"]["ducts"]:
        d.pop("supply_leakage_cfm_at_25pa", None)
        d.pop("return_leakage_cfm_at_25pa", None)
    return house


def test_missing_duct_leakage_warns_and_is_listed_as_assumed(capsys, tmp_path):
    f = tmp_path / "noleak.rtn.json"
    f.write_text(json.dumps(_house_without_duct_leakage()))
    code, doc = run_json(capsys, "validate", str(f))
    assert code == 0 and any("no duct leakage is given" in i["message"] for i in doc["issues"])
    code, doc = run_json(capsys, "calculate", str(f))
    assumed = {a["name"]: a["value"] for a in doc["baseline"]["defaults_used"]}
    assert assumed["duct_leakage_when_not_given"] == 0.2
    assert assumed["duct_leakage_supply_share_when_not_given"] == 0.5


def test_repeated_assumed_values_are_counted_not_repeated(capsys):
    code, out, _ = run(capsys, "calculate", OLD)
    lines = [ln for ln in out.splitlines() if ln.strip().startswith("interior_shading_coefficient")]
    assert len(lines) == 1 and "more" in lines[0]


def test_guide_without_station_list(capsys):
    _, full, _ = run(capsys, "guide")
    _, short, _ = run(capsys, "guide", "--no-stations")
    assert "Laguardia" in full and "Laguardia" not in short and "rightton stations" in short
    _, fmt, _ = run(capsys, "guide", "--format")
    assert fmt.startswith("# RightTon house file format")
