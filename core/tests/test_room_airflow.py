"""Room airflow: system cfm (reference rule) shared by room load (RightTon's method)."""
import json
from pathlib import Path
from types import SimpleNamespace as NS

from conftest import approx
from rightton import api, model as M
from rightton.room_airflow import room_airflows

ROOT = Path(__file__).resolve().parents[2]


def building(**system):
    rooms = [NS(id="a"), NS(id="b"), NS(id="c")]
    ds = M.DistributionSystem(zone="z", id="s", **system)
    return NS(distribution_systems=[ds], zone_rooms=lambda zone: rooms)


ZONE = {"z": NS(heat_total=24000.0, cool_total=18000.0)}
ROOMS = {"a": NS(heat_total=12000.0, cool_sensible=6000.0),
         "b": NS(heat_total=6000.0, cool_sensible=6000.0),
         "c": NS(heat_total=6000.0, cool_sensible=3000.0)}


def test_heat_pump_airflow_shared_by_room_load():
    """System: 360 cfm/ton x 24,000 Btu/h / 12,000 = 720 cfm heating; 360 x 18,000 / 12,000 = 540 cfm cooling.
    Rooms (heating loads 12,000 / 6,000 / 6,000 Btu/h): 720 x 1/2 = 360, 720 x 1/4 = 180, 180 cfm.
    Rooms (sensible cooling 6,000 / 6,000 / 3,000 Btu/h): 540 x 6/15 = 216, 216, 540 x 3/15 = 108 cfm."""
    [a] = room_airflows(building(heating_cfm_per_ton=360.0), ZONE, ROOMS)
    assert a.heating_cfm == 720.0 and a.cooling_cfm == 540.0
    assert a.rooms["a"] == approx((360.0, 216.0)) and a.rooms["b"] == approx((180.0, 216.0))
    assert a.rooms["c"] == approx((180.0, 108.0)) and a.rooms_without_register == []


def test_rooms_without_a_register_get_no_air_and_the_others_carry_it():
    """Registers in a and b only. Heating 720 cfm: a = 720 x 12/18 = 480, b = 720 x 6/18 = 240 cfm.
    Cooling 540 cfm: a = b = 540 x 6/12 = 270 cfm. Furnace default 240 cfm/ton gives 480 cfm heating."""
    [a] = room_airflows(building(heating_cfm_per_ton=360.0, supply_rooms=["a", "b"]), ZONE, ROOMS)
    assert set(a.rooms) == {"a", "b"} and a.rooms_without_register == ["c"]
    assert a.rooms["a"] == approx((480.0, 270.0)) and a.rooms["b"] == approx((240.0, 270.0))
    [f] = room_airflows(building(supply_rooms=["a", "b"]), ZONE, ROOMS)
    assert f.heating_cfm == 480.0  # 240 cfm/ton x 2 tons


def test_hydronic_heating_has_no_airflow():
    [a] = room_airflows(building(heats_with_air=False), ZONE, ROOMS)
    assert a.heating_cfm is None and a.rooms["a"][0] is None and a.cooling_cfm == 540.0


def test_api_reports_airflow_for_the_old_house_example():
    """Heat pump, zone loads 41,515.6 / 45,796.1 Btu/h: 360 x 41,515.6 / 12,000 = 1,245.5 -> 1,245 cfm
    (rounded half up, as the reference rounds), 360 x 45,796.1 / 12,000 = 1,373.9 -> 1,374 cfm."""
    house = json.loads((ROOT / "examples" / "old-house.rtn.json").read_text())
    r = api.calculate(house)["baseline"]
    [a] = r["airflow"]
    assert a["heating_cfm"] == 1245.0 and a["cooling_cfm"] == 1374.0
    assert abs(sum(x["heating_cfm"] for x in a["rooms"]) - 1245) <= len(a["rooms"])  # whole-cfm rounding
    assert [x["id"] for x in a["rooms_without_register"]] == ["attic"]
