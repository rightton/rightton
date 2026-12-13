"""HPXML export: the file read back by the validation reader gives the same loads.

The reader (validation/hpxml_reader.py) is the code that reads OpenStudio-HPXML's
files for the reference comparison, so a round trip through it checks that every
value lands where an HPXML tool looks for it. Schema checks need the HPXML schema
files, which are not kept here: see tools/check_hpxml.py.
"""

import json
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from conftest import approx
from rightton import api, engine, housefile, hpxml_export, model as M, weather

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "validation"))
import compare  # noqa: E402
import hpxml_reader  # noqa: E402

NS = {"h": hpxml_export.NAMESPACE}


def _weather_like(c: M.DesignConditions) -> weather.Weather:
    """Weather whose derived values equal the house's resolved conditions, so the reader does not need the EPW."""
    return weather.Weather(
        city="", wmo="", latitude_deg=c.latitude_deg, longitude_deg=0.0, elevation_ft=c.elevation_ft,
        heating_drybulb_f=c.heating_design_temp_f, cooling_drybulb_f=c.cooling_design_temp_f, daily_temp_range_f=20.0,
        cooling_humidity_ratio=c.cooling_humidity_ratio, annual_avg_drybulb_f=c.annual_avg_drybulb_f,
        monthly_avg_drybulb_f=[], shallow_ground_monthly_f=[c.ground_temp_winter_f, c.ground_temp_summer_f], wsf=c.wsf)


def round_trip(house, tmp_path, monkeypatch):
    """(loads before, loads after export and read-back, notes)"""
    before = housefile.to_building(house).building
    text, notes = hpxml_export.export(house)
    path = tmp_path / "house.xml"
    path.write_text(text)
    monkeypatch.setattr(hpxml_reader, "load_weather", lambda *_: _weather_like(before.conditions))
    after = hpxml_reader.load(path, tmp_path)
    return engine.calculate(before).building, engine.calculate(after).building, notes


def totals(loads):
    return loads.heat_total, loads.cool_sensible, loads.cool_latent


@pytest.mark.parametrize("name", ["nrel-base-house.rtn.json", "llm-written-brick-bungalow.rtn.yaml"])
def test_examples_round_trip_exactly(name, tmp_path, monkeypatch):
    before, after, _ = round_trip(housefile.load(ROOT / "examples" / name), tmp_path, monkeypatch)
    for a, b in zip(totals(before), totals(after)):
        assert b == approx(a, rel=1e-6, abs_=0.01)


def test_old_house_differences_are_the_ones_noted(tmp_path, monkeypatch):
    before, after, notes = round_trip(housefile.load(ROOT / "examples" / "old-house.rtn.json"), tmp_path, monkeypatch)
    assert after.heat_total == approx(before.heat_total, rel=1e-6)
    # The dehumidifier's -1,200 Btu/h latent and +1,800 Btu/h sensible are entered as equipment; HPXML has only
    # room internal gains, which cannot be negative: sensible moves over (3,090 + 1,800 = 4,890), latent is lost.
    assert (before.cool_internal_sens, before.cool_equipment_sens) == (approx(3090.0), approx(1800.0))
    assert (after.cool_internal_sens, after.cool_equipment_sens) == (approx(4890.0), 0.0)
    assert after.cool_latent - before.cool_latent == approx(1200.0, rel=1e-6)
    joined = " ".join(notes)
    assert "moisture removed by equipment is left out" in joined
    assert 'Space "front-porch"' in joined and "written as next to outdoors" in joined


def test_reference_houses_round_trip(tmp_path, monkeypatch):
    """Every house the reference comparison uses survives the trip within 0.1 %, except where the
    notes say the airflow per ton could not be written (it changes duct loads)."""
    checked = 0
    for p in sorted(compare.HOUSES_DIR.glob("*.xml.gz")):
        try:
            bldg = hpxml_reader.load(p, compare.EPW_DIR)
        except hpxml_reader.Unsupported:
            continue
        with monkeypatch.context() as m:
            before, after, notes = round_trip(housefile.from_building(bldg), tmp_path, m)
        checked += 1
        if any("airflow per ton" in n for n in notes):
            continue
        for a, b in zip(totals(before), totals(after)):
            assert b == approx(a, rel=1e-3, abs_=1.0), p.name
    assert checked >= 121


def test_file_has_hpxml_namespace_and_resolved_values():
    house = housefile.load(ROOT / "examples" / "nrel-base-house.rtn.json")
    text, _ = hpxml_export.export(house)
    root = ET.fromstring(text)
    assert root.tag == f"{{{hpxml_export.NAMESPACE}}}HPXML" and root.get("schemaVersion") == "5.0"
    mj = root.find("h:Building/h:BuildingDetails/h:BuildingSummary/h:extension/h:HVACSizingControl/h:ManualJInputs", NS)
    c = housefile.to_building(house).building.conditions
    assert float(mj.find("h:HeatingDesignTemperature", NS).text) == approx(c.heating_design_temp_f)
    assert float(mj.find("h:CoolingSetpoint", NS).text) == approx(c.cooling_setpoint_f)
    epw = root.find("h:Building/h:BuildingDetails/h:ClimateandRiskZones/h:WeatherStation/h:extension/h:EPWFilePath", NS)
    assert epw.text.endswith(".epw")


def test_ids_become_xml_names():
    """HPXML ids are XML names: they cannot start with a digit, and every id in the file is unique."""
    house = housefile.load(ROOT / "examples" / "nrel-base-house.rtn.json")
    rid = housefile.plain(house)["rooms"][0]["id"]
    house = json.loads(json.dumps(house).replace(f'"{rid}"', '"1st floor"'))
    root = ET.fromstring(hpxml_export.export(house)[0])
    ids = [el.get("id") for el in root.iter() if el.get("id")]
    assert "id_1st_floor" in ids
    assert len(ids) == len(set(ids))


def test_building_volume_adds_back_the_below_grade_part():
    """Default-table leakage uses the above-grade volume; HPXML tools get it by subtracting the below-grade
    part of a conditioned basement from ConditionedBuildingVolume, so the export adds it back.
    Basement: 1,000 ft2 slab; walls 128 ft long x 8 ft high (1,024 ft2), 6 ft below grade.
    Below-grade part = (6 x 1,024 / 8) / 128 x 1,000 = 768 / 128 x 1,000 = 6,000 ft3; 12,000 + 6,000 = 18,000 ft3."""
    c = M.DesignConditions(0.0, 95.0, "medium", 30.0, 40.0)
    bldg = M.Building(
        conditions=c, zones=[M.Zone("z")],
        rooms=[M.Room("up", "z", 1000.0), M.Room("bsmt", "z", 1000.0, below_grade=True)],
        foundation_walls=[M.FoundationWall("fw", "bsmt", area_ft2=1024.0, height_ft=8.0, depth_below_grade_ft=6.0)],
        slabs=[M.Slab("sl", "bsmt", 1000.0, 128.0)],
        infiltration=M.Infiltration(method="default_table", leakiness="average"),
        above_grade_volume_ft3=12000.0)
    assert hpxml_export._building_volume(bldg, 16000.0) == approx(18000.0)
    bldg.infiltration = M.Infiltration(ach50=5.0)  # blower door: the room volume is written as is
    assert hpxml_export._building_volume(bldg, 16000.0) == 16000.0


def test_api_returns_text_and_notes():
    house = housefile.load(ROOT / "examples" / "old-house.rtn.json")
    out = api.hpxml({"house": house})
    assert out["text"].startswith("<?xml")
    assert any("placeholder" in n for n in out["notes"])
