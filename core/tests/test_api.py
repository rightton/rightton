"""The JSON interface used by the web app."""

import json
from pathlib import Path

from conftest import approx
from rightton import api, housefile

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


def call(name, payload):
    out = json.loads(api.call(name, json.dumps(payload)))
    assert out["ok"], out
    return out["result"]


def test_calculate_base_house_matches_reference_and_adds_up():
    out = call("calculate", housefile.load(EXAMPLES / "nrel-base-house.rtn.json"))
    b = out["baseline"]["building"]
    # Reference engine: 41,543 / 27,993 / 265 Btu/h
    assert (round(b["heating_btuh"]), round(b["cooling_sensible_btuh"]), round(b["cooling_latent_btuh"])) == (41543, 27993, 265)
    # Components add up to the totals shown
    assert sum(c["btuh"] for c in b["heating_components"]) == approx(b["heating_btuh"], rel=1e-4)
    assert sum(c["btuh"] for c in b["cooling_sensible_components"]) == approx(b["cooling_sensible_btuh"], rel=1e-4)
    assert sum(c["btuh"] for c in b["cooling_latent_components"]) == approx(b["cooling_latent_btuh"], rel=1e-3)
    # (27,993 + 265) / 12,000 = 2.355 tons; sizing range 90 % .. 115 % of 28,258 = 25,432 .. 32,497
    assert b["cooling_tons"] == approx(2.355, rel=1e-3)
    sizing = out["baseline"]["sizing"]
    assert (sizing["cooling_capacity_min_btuh"], sizing["cooling_capacity_max_btuh"]) == (25432, 32497)
    assert sizing["heating_capacity_min_btuh"] == 41543
    # The blower-door conversion is shown: 80 cfm heating, 41 cfm cooling (reference output)
    assert round(out["baseline"]["infiltration"]["heating_cfm"]) == 80
    assert 40.4 < out["baseline"]["infiltration"]["cooling_cfm"] < 41.5


def test_calculate_old_house_scenarios_and_rooms():
    out = call("calculate", housefile.load(EXAMPLES / "old-house.rtn.yaml"))
    assert out["valid"] and len(out["scenarios"]) == 5
    base = out["baseline"]
    assert all("result" in s for s in out["scenarios"])
    assert all(s["result"]["building"]["heating_btuh"] < base["building"]["heating_btuh"] for s in out["scenarios"])
    rooms = {r["id"]: r for r in base["rooms"]}
    assert rooms["parlor"]["name"] == "Parlor" and rooms["sunroom"]["cooling_sensible_btuh"] > 0
    # Rooms add up to the house (zone-level excursion aside)
    total = sum(r["heating_btuh"] for r in base["rooms"])
    assert total == approx(base["building"]["heating_btuh"], rel=1e-3)
    assert any(d["name"] == "occupant_count_from_bedrooms" for d in base["defaults_used"])
    assert any(i["confidence"] == "measured" for i in out["stated_inputs"])
    assert base["design"]["space_temps_f"]


def test_invalid_house_returns_issues_not_results():
    house = housefile.load(EXAMPLES / "nrel-base-house.rtn.json")
    house["rooms"][0]["zone"] = "nowhere"
    out = call("calculate", house)
    assert out["valid"] is False and out["baseline"] is None
    assert "is not defined in zones" in out["issues"][0]["message"]


def test_assembly_layer_builder():
    # Plaster on lath 0.51 + empty cavity 1.0 (framing 3.75 in softwood = 4.684) + board 0.937 + siding 1.056, films 0.89
    # cavity path 4.393; framing path 8.077; U = 0.2 / 8.077 + 0.8 / 4.393 = 0.02476 + 0.18211 = 0.20687 -> R 4.83
    house = housefile.load(EXAMPLES / "old-house.rtn.yaml")
    out = call("assembly", house["assemblies"][0])
    assert out["ok"] and out["r_value"] == approx(4.83, rel=2e-3)
    assert out["cavity_path_r"] == approx(4.39, rel=2e-3) and len(out["layers"]) == 4
    assert out["r_value_sheltered"] > out["r_value"]
    bad = call("assembly", {"id": "x", "type": "wall", "layers": [{"material": "nope"}]})
    assert bad["ok"] is False and "materials list" in bad["error"]
    assert call("assembly", {"id": "x", "type": "wall", "r_value_hr_ft2_f_btu": 20})["u_factor"] == 0.05


def test_library_and_conversions():
    lib = call("library", {})
    assert lib["format_version"] == "1.2.0" and len(lib["stations"]) >= 20 and lib["schema"]["title"]
    text = (EXAMPLES / "old-house.rtn.yaml").read_text()
    as_json = call("to_json", {"text": text, "format": "yaml"})
    assert as_json == (EXAMPLES / "old-house.rtn.json").read_text()
    assert housefile.loads(call("to_yaml", json.loads(as_json)), "yaml") == json.loads(as_json)
    bad = json.loads(api.call("to_json", json.dumps({"text": "{oops", "format": "json"})))
    assert bad["ok"] is False and "not valid JSON" in bad["error"]


def test_weather_file_from_epw_text(tmp_path):
    from test_weather import write_epw
    text = write_epw(tmp_path / "t.epw", lambda i: 10.0).read_text()
    wf = call("weather_file_from_epw", text)["weather_file"]
    assert wf["city"] == "Testville" and wf["heating_drybulb_f"] == 14.0 and wf["cooling_drybulb_f"] == 91.4
    assert len(wf["shallow_ground_monthly_f"]) == 12


def test_weather_file_follows_cooling_setpoint(tmp_path):
    """A weather file is used like a station, so indoor humidity follows the cooling setpoint.

    Hand calculation at 1000 ft (p = 14.17 psia), 50 % RH indoors:
      75 F: pv = 0.5 x 0.4298 = 0.2149 psia, w = 0.622 x 0.2149 / (14.17 - 0.2149) = 0.009579 lb/lb
      72 F: pv = 0.5 x 0.3886 = 0.1943 psia, w = 0.622 x 0.1943 / (14.17 - 0.1943) = 0.008647 lb/lb
    Moving the setpoint from 75 F to 72 F raises the humidity difference by
      (0.009579 - 0.008647) x 7000 gr/lb = 6.5 gr/lb.
    """
    from test_weather import write_epw
    wf = call("weather_file_from_epw", write_epw(tmp_path / "t.epw", lambda i: 10.0).read_text())["weather_file"]

    def diff(setpoint_f):
        loc = {"weather_file": wf, "design_conditions": {"cooling_setpoint_f": setpoint_f}}
        fields = {f["key"]: f for f in call("location", {"location": loc})["fields"]}
        return fields["humidity_difference_gr_lb"]["value"]
    assert diff(72) - diff(75) == approx(6.5, abs_=0.15)


def test_location_reports_where_each_value_comes_from():
    out = call("location", {"location": {"weather_station_id": "725650", "design_conditions": {
        "heating_outdoor_temp_f": {"value": 0, "source": "my notes"}, "cooling_setpoint_f": 72}}})
    assert out["source"] == {"kind": "station", "name": "Denver Intl AP, CO"} and out["error"] is None
    f = {x["key"]: x for x in out["fields"]}
    # Entered values win, and say what the station would have given (Denver 99 % drybulb, data/weather_stations.json)
    assert f["heating_outdoor_temp_f"]["origin"] == "entered" and f["heating_outdoor_temp_f"]["value"] == 0
    assert f["heating_outdoor_temp_f"]["source_value"] == 6.8 and f["heating_outdoor_temp_f"]["note"] == "my notes"
    assert f["cooling_outdoor_temp_f"]["origin"] == "station" and f["cooling_outdoor_temp_f"]["value"] == 91.76
    assert f["cooling_setpoint_f"]["origin"] == "entered" and f["cooling_setpoint_f"]["source_value"] == 75.0
    assert f["heating_setpoint_f"]["origin"] == "default" and f["heating_setpoint_f"]["value"] == 70.0


def test_location_without_a_weather_source():
    out = call("location", {"location": {"design_conditions": {"heating_outdoor_temp_f": 10}}})
    f = {x["key"]: x for x in out["fields"]}
    assert out["source"]["kind"] == "none" and "must give" in out["error"]
    assert f["cooling_outdoor_temp_f"]["origin"] == "missing" and f["heating_outdoor_temp_f"]["origin"] == "entered"
    assert f["weather_shielding_factor"]["origin"] == "default"


def test_two_weather_sources_are_refused(tmp_path):
    from test_weather import write_epw
    wf = call("weather_file_from_epw", write_epw(tmp_path / "t.epw", lambda i: 10.0).read_text())["weather_file"]
    out = call("location", {"location": {"weather_station_id": "725650", "weather_file": wf}})
    assert "both weather_station_id and weather_file" in out["error"]


def test_older_file_with_epw_values_in_design_conditions_still_calculates():
    """Before 1.2 the app wrote EPW values into design_conditions; they now read as entered values."""
    src = "EPW weather file: Testville (WMO 999999)"
    dc = {"heating_outdoor_temp_f": {"value": 14.0, "source": src, "confidence": "default"},
          "cooling_outdoor_temp_f": {"value": 91.4, "source": src, "confidence": "default"},
          "daily_temp_range": "medium", "humidity_difference_gr_lb": {"value": 20.0, "source": src},
          "latitude_deg": {"value": 40.0, "source": src}}
    out = call("location", {"location": {"weather_station_name": "Testville", "design_conditions": dc}})
    f = {x["key"]: x for x in out["fields"]}
    assert out["error"] is None and f["heating_outdoor_temp_f"]["origin"] == "entered"
    assert f["heating_outdoor_temp_f"]["note"] == src and f["humidity_difference_gr_lb"]["value"] == 20.0


def test_denver_station_humidity_difference_matches_reference():
    """Denver (725650) with no pinned values gives the reference engine's -28.8 gr/lb.

    Hand calculation (OS-HPXML defaults.rb: humidity setpoint 45 % because the summer is dry):
      p at 5413.4 ft = 14.696 x (1 - 6.8754e-6 x 5413.4)^5.2559 = 12.04 psia
      pw at 75 F, 45 % = 0.45 x 0.4298 = 0.1934 psia
      w_in = 0.62198 x 0.1934 / (12.04 - 0.1934) = 0.01016 lb/lb
      (0.00605 - 0.01016) x 7000 = -28.8 gr/lb
    """
    f = {x["key"]: x for x in call("location", {"location": {"weather_station_id": "725650"}})["fields"]}
    assert f["cooling_indoor_humidity_frac"]["value"] == 0.45
    assert f["humidity_difference_gr_lb"]["value"] == approx(-28.8, abs_=0.05)
