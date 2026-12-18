"""The assumed duct leakage when a ducts entry gives none.

Default: 20% of system airflow leaks to outside (ResStock mean), half supply and
half return (BuildResidentialHPXML), scaled by the share of the ducts outside the
conditioned envelope. Expected values below are worked by hand.
"""
import json
from pathlib import Path

import pytest

from rightton import housefile, validate
from rightton.housefile import HouseFileError

NREL = Path(__file__).resolve().parents[2] / "examples" / "nrel-base-house.rtn.json"


def _house(segments=None):
    house = json.loads(NREL.read_text())
    d = house["air"]["ducts"][0]
    d.pop("supply_leakage_cfm_at_25pa")
    d.pop("return_leakage_cfm_at_25pa")
    if segments is not None:
        d["segments"] = segments
    return house


def _system(house):
    return housefile.to_building(house).building.distribution_systems[0]


def test_area_based_share_outside():
    # Supply: 546.75 ft2 in the attic of 546.75 + 182.25 = 729 ft2, so 0.75 outside.
    # Return: 202.5 of 202.5 + 67.5 = 270 ft2, so 0.75 outside.
    # Supply leakage = 0.20 x 0.5 x 0.75 = 0.075 of airflow; return the same.
    ds = _system(_house())
    assert ds.leakage_units == "fraction"
    assert ds.supply_leakage == pytest.approx(0.075)
    assert ds.return_leakage == pytest.approx(0.075)


def test_share_based_rest_counts_as_inside():
    # Supply: 0.6 in the attic, 0.4 in a room -> 0.20 x 0.5 x 0.6 = 0.06.
    # Return: 0.3 in the attic, nothing else listed -> 0.20 x 0.5 x 0.3 = 0.03.
    segs = [{"type": "supply", "location": "attic-unvented", "share_of_ducts_frac": 0.6},
            {"type": "supply", "location": "conditioned-space", "share_of_ducts_frac": 0.4},
            {"type": "return", "location": "attic-unvented", "share_of_ducts_frac": 0.3}]
    ds = _system(_house(segs))
    assert ds.supply_leakage == pytest.approx(0.06)
    assert ds.return_leakage == pytest.approx(0.03)


def test_all_inside_means_no_assumed_leakage():
    segs = [{"type": "supply", "location": "conditioned-space", "share_of_ducts_frac": 1.0},
            {"type": "return", "location": "basement-conditioned", "share_of_ducts_frac": 1.0}]
    ds = _system(_house(segs))
    assert ds.supply_leakage == 0.0 and ds.return_leakage == 0.0


def test_all_outdoors_gets_full_default():
    # An open crawlspace written as "outdoors": 0.20 x 0.5 x 1.0 = 0.10 each side.
    segs = [{"type": "supply", "location": "outdoors", "share_of_ducts_frac": 1.0},
            {"type": "return", "location": "outdoors", "share_of_ducts_frac": 1.0}]
    ds = _system(_house(segs))
    assert ds.supply_leakage == pytest.approx(0.10) and ds.return_leakage == pytest.approx(0.10)


def test_leakage_raises_duct_load():
    # Leakage that is not given used to count as zero; the default must add load.
    zero = _house()
    zero["air"]["ducts"][0]["supply_leakage_frac"] = 0.0
    zero["air"]["ducts"][0]["return_leakage_frac"] = 0.0
    from rightton import api
    assumed = api.calculate(_house())["baseline"]["building"]["heating_btuh"]
    none = api.calculate(zero)["baseline"]["building"]["heating_btuh"]
    assert assumed > none


def test_mixed_units_in_one_system_is_an_error():
    house = _house()
    extra = {"id": "ducts-2", "system": "system-1", "supply_leakage_cfm_at_25pa": 10.0,
             "segments": [{"type": "supply", "location": "outdoors", "surface_area_ft2": 10.0}]}
    house["air"]["ducts"].append(extra)
    with pytest.raises(HouseFileError, match="different units"):
        housefile.to_building(house)


def test_shares_over_one_is_an_error_and_under_one_warns():
    over = _house([{"type": "supply", "location": "outdoors", "share_of_ducts_frac": 0.7},
                   {"type": "supply", "location": "conditioned-space", "share_of_ducts_frac": 0.5}])
    assert any("must not exceed 1" in i.message for i in validate.validate(over) if i.level == "error")
    under = _house([{"type": "supply", "location": "outdoors", "share_of_ducts_frac": 0.7}])
    assert any("30% is treated as inside" in i.message for i in validate.validate(under))
