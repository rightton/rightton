"""Design airflow by room: each system's airflow shared among the rooms it supplies.

System airflow is the reference engine's rule (OS-HPXML hvac_sizing.rb calc_airflow_rate, via
rightton.ducts.airflow_cfm): cfm per ton x the zone's load in tons, ducts included. The reference sizes
the whole system only; sharing it among rooms is RightTon's method, not ported:

    room cfm = system cfm x room load / sum of the loads of the rooms with a supply register

Heating uses each room's heating load; cooling uses each room's sensible cooling load, since supply air
removes sensible heat from the room (latent is removed at the coil). Room loads here already include
their share of duct losses (rightton.engine) and exclude ventilation, which is a zone load. Rooms in the
zone without a supply register get no air; their load is still in the system total, so the other rooms
carry it. This is what a contractor checks register sizes against; it is not duct design.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import model as M
from .ducts import airflow_cfm


@dataclass
class SystemAirflow:
    system: str
    zone: str
    heating_cfm: float | None  # None when the system does not heat with air
    cooling_cfm: float | None
    rooms: dict[str, tuple[float | None, float | None]] = field(default_factory=dict)  # room -> (heating, cooling)
    rooms_without_register: list[str] = field(default_factory=list)


def _share(total: float, weights: dict[str, float]) -> dict[str, float]:
    s = sum(max(w, 0.0) for w in weights.values())
    if s <= 0.0:
        return {k: 0.0 for k in weights}
    return {k: total * max(w, 0.0) / s for k, w in weights.items()}


def room_airflows(bldg: M.Building, zone_loads: dict, room_loads: dict) -> list[SystemAirflow]:
    """Airflow (cfm) of each system and each room it supplies. zone_loads and room_loads are
    rightton.engine.Loads by id (Results.zones and Results.rooms)."""
    out = []
    for ds in bldg.distribution_systems:
        zone_rooms = [r.id for r in bldg.zone_rooms(ds.zone)]
        supplied = [r for r in (ds.supply_rooms if ds.supply_rooms is not None else zone_rooms) if r in room_loads]
        z = zone_loads[ds.zone]
        heat = airflow_cfm(ds.heating_cfm_per_ton, z.heat_total) if ds.has_heating and ds.heats_with_air else None
        cool = airflow_cfm(ds.cooling_cfm_per_ton, z.cool_total) if ds.has_cooling and ds.cools_with_air else None
        h_share = _share(heat, {r: room_loads[r].heat_total for r in supplied}) if heat is not None else {}
        c_share = _share(cool, {r: room_loads[r].cool_sensible for r in supplied}) if cool is not None else {}
        out.append(SystemAirflow(
            system=ds.id, zone=ds.zone, heating_cfm=heat, cooling_cfm=cool,
            rooms={r: (h_share.get(r), c_share.get(r)) for r in supplied},
            rooms_without_register=[r for r in zone_rooms if r not in supplied]))
    return out
