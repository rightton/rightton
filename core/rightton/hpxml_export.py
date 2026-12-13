"""Write a RightTon house as an HPXML file (schema 5.0, OpenStudio-HPXML flavor).

The file holds the engine inputs RightTon resolved from the house file (with
RightTon's defaults filled in), so another HPXML tool starts from the same
house. It is not load math: values are moved across, not calculated.

HPXML cannot carry everything RightTon does. ``export`` returns a list of plain
notes for each thing left out or approximated, so the user knows what the other
tool will not see. Equipment type, fuel and efficiency do not affect design
loads, so where the house file does not give them, placeholders are written and
noted.

Element names and order follow HPXML.xsd and the OpenStudio-HPXML sample files
(https://github.com/NREL/OpenStudio-HPXML, ``workflow/sample_files``); location
names mirror ``validation/hpxml_reader.py``, which reads such files back.
"""

from __future__ import annotations

import re
from typing import Optional
from xml.etree import ElementTree as ET

from . import housefile, model as M

NAMESPACE = "http://hpxmlonline.com/2025/12"
SCHEMA_VERSION = "5.0"

BUFFER_LOCATIONS = {
    "attic_vented": "attic - vented", "attic_unvented": "attic - unvented",
    "crawlspace_vented": "crawlspace - vented", "crawlspace_unvented": "crawlspace - unvented",
    "basement_unconditioned": "basement - unconditioned", "garage": "garage",
}
# HPXML locations whose temperature is a fixed blend, as (min temp F, indoor, outdoor, ground weight, duct regain).
# Mirrors Geometry.get_temperature_scheduled_space_values in OpenStudio-HPXML.
WEIGHTED_LOCATIONS = {
    "other heated space": (68.0, 0.5, 0.5, 0.0, 0.0),
    "other multifamily buffer space": (50.0, 0.5, 0.5, 0.0, 0.0),
    "other non-freezing space": (40.0, 0.0, 1.0, 0.0, 0.0),
    "exterior wall": (None, 0.5, 0.5, 0.0, 0.5),
    "under slab": (None, 0.0, 0.0, 1.0, 0.83),
    "other housing unit": (None, 1.0, 0.0, 0.0, 0.0),
}
WALL_TYPES = {
    "wood_stud": "WoodStud", "steel_stud": "SteelFrame", "double_wood_stud": "DoubleWoodStud",
    "sip": "StructuralInsulatedPanel", "cmu": "ConcreteMasonryUnit", "brick": "StructuralBrick",
    "adobe": "Adobe", "concrete": "SolidConcrete", "stone": "Stone", "log": "LogWall",
    "icf": "InsulatedConcreteForms", "straw_bale": "StrawBale",
}
FOUNDATION_WALL_TYPES = {
    "solid_concrete": "solid concrete", "double_brick": "double brick", "wood": "wood",
    "concrete_block": "concrete block", "concrete_block_solid_core": "concrete block solid core",
    "concrete_block_perlite_core": "concrete block perlite core",
    "concrete_block_foam_core": "concrete block foam core",
    "concrete_block_vermiculite_core": "concrete block vermiculite core",
}
ROOF_TYPES = {
    "asphalt_shingles": "asphalt or fiberglass shingles", "shingles": "shingles",
    "wood_shingles": "wood shingles or shakes", "metal": "metal surfacing",
    "plastic_rubber": "plastic/rubber/synthetic sheeting", "eps": "expanded polystyrene sheathing",
    "clay_tile": "slate or tile shingles", "concrete": "concrete",
}
GLASS_LAYERS = {1: "single-pane", 2: "double-pane", 3: "triple-pane"}
GLASS_TYPES = {
    "clear": "clear", "tinted": "tinted", "reflective": "reflective", "tinted_reflective": "tinted/reflective",
    "low_e": "low-e", "low_e_low_solar": "low-e, low-solar-gain", "low_e_high_solar": "low-e, high-solar-gain",
}
FAN_TYPES = {"supply": "supply only", "exhaust": "exhaust only", "balanced": "balanced",
             "erv": "energy recovery ventilator", "hrv": "heat recovery ventilator"}
LEAKAGE_UNITS = {"cfm25": "CFM25", "cfm50": "CFM50", "fraction": "Percent"}


def _fmt(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(round(value, 6))
    return str(value)


def _add(parent, tag, value=None, **attrs):
    el = ET.SubElement(parent, tag, {k: str(v) for k, v in attrs.items()})
    if value is not None:
        el.text = _fmt(value)
    return el


def _weighted_location(space: M.BufferSpace) -> Optional[str]:
    key = (space.min_temp_f, space.indoor_weight, space.outdoor_weight, space.ground_weight, space.duct_regain)
    for name, values in WEIGHTED_LOCATIONS.items():
        if all((a is None and b is None) or (a is not None and b is not None and abs(a - b) < 1e-6)
               for a, b in zip(key, values)):
            return name
    return None


def export(house: dict, scenario: Optional[str] = None) -> tuple[str, list[str]]:
    """HPXML text for the house (or one of its scenarios), and notes on what HPXML could not carry."""
    conv = housefile.to_building(house, scenario)
    bldg = conv.building
    h = housefile.plain(housefile.apply_scenario(house, scenario) if scenario else house)
    notes: list[str] = []

    def note(text):
        if text not in notes:
            notes.append(text)

    # --- ids: HPXML ids are XML names, unique in the file -----------------------------
    taken: set[str] = set()
    id_of: dict[tuple[str, str], str] = {}

    def xml_id(kind: str, original: str) -> str:
        key = (kind, original)
        if key in id_of:
            return id_of[key]
        base = re.sub(r"[^A-Za-z0-9_.-]", "_", str(original)) or "id"
        if not re.match(r"[A-Za-z_]", base):
            base = "id_" + base
        candidate, n = base, 2
        while candidate in taken:
            candidate, n = f"{base}_{n}", n + 1
        taken.add(candidate)
        id_of[key] = candidate
        return candidate

    # --- locations -------------------------------------------------------------------
    detached = bldg.facility_type == "single_family_detached"
    buffer_location: dict[str, str] = {}
    seen_kinds: dict[str, str] = {}
    for space in bldg.buffer_spaces:
        if space.kind == "weighted":
            loc = _weighted_location(space)
            if loc is not None and loc.startswith("other ") and loc != "other housing unit" and detached:
                loc = None
            if loc is None:
                loc = "outside"
                note(f'Space "{space.id}" has a temperature blend HPXML has no place for in this kind of house; '
                     "surfaces next to it are written as next to outdoors.")
        else:
            loc = BUFFER_LOCATIONS[space.kind]
        if loc in seen_kinds:
            note(f'Spaces "{seen_kinds[loc]}" and "{space.id}" are both "{loc}"; HPXML treats them as one space.')
        else:
            seen_kinds[loc] = space.id
        buffer_location[space.id] = loc
        if space.heating_design_temp_f is not None or space.cooling_design_temp_f is not None:
            note(f'Space "{space.id}": the design temperatures you set are not in HPXML; '
                 "the other tool will calculate its own.")

    def location(ref: str) -> str:
        if bldg.is_room(ref):
            return "basement - conditioned" if bldg.room(ref).below_grade else "conditioned space"
        if ref in buffer_location:
            return buffer_location[ref]
        return {M.OUTSIDE: "outside", M.GROUND: "ground", M.ADIABATIC: "other housing unit"}[ref]

    # --- document skeleton -------------------------------------------------------------
    root = ET.Element("HPXML", {"xmlns": NAMESPACE, "schemaVersion": SCHEMA_VERSION})
    header = _add(root, "XMLTransactionHeaderInformation")
    _add(header, "XMLType", "HPXML")
    _add(header, "XMLGeneratedBy", "RightTon")
    _add(header, "CreatedDateAndTime", "2000-01-01T00:00:00-00:00")
    _add(header, "Transaction", "create")
    _add(root, "SoftwareInfo")
    building = _add(root, "Building")
    _add(building, "BuildingID", id=xml_id("building", "MyBuilding"))
    site = _add(building, "Site")
    _add(site, "SiteID", id=xml_id("site", "SiteID"))
    status = _add(building, "ProjectStatus")
    _add(status, "EventType", "proposed workscope")
    details = _add(building, "BuildingDetails")

    c = bldg.conditions
    summary = _add(details, "BuildingSummary")
    bsite = _add(summary, "Site")
    inf = bldg.infiltration
    if inf is not None and inf.site_shielding != "normal":
        _add(bsite, "ShieldingofHome", {"exposed": "exposed", "well_shielded": "well-shielded"}[inf.site_shielding])
    soil = _add(bsite, "Soil")
    _add(soil, "Conductivity", c.ground_conductivity_btu_h_ft_f)

    construction = _add(summary, "BuildingConstruction")
    if inf is not None and inf.method != "blower_door":
        _add(construction, "YearBuilt", 2000)
        note("Year built is a placeholder (2000). HPXML tools use it with the leakiness description to estimate "
             "air leakage for energy models; RightTon's design loads do not use it.")
    _add(construction, "ResidentialFacilityType",
         "single-family detached" if bldg.facility_type == "single_family_detached" else "single-family attached")
    if inf is not None and inf.unit_height_above_grade_ft and bldg.facility_type != "single_family_detached":
        _add(construction, "UnitHeightAboveGrade", inf.unit_height_above_grade_ft)
    below_grade_rooms = any(r.below_grade for r in bldg.rooms)
    stories = bldg.stories_above_grade
    _add(construction, "NumberofConditionedFloors", stories + (1 if below_grade_rooms else 0))
    _add(construction, "NumberofConditionedFloorsAboveGrade", stories)
    cfa = bldg.cfa_ft2
    room_volume = bldg.room_volume_ft3()
    heights = {r.ceiling_height_ft for r in bldg.rooms}
    if len(heights) > 1:
        note("Rooms have different ceiling heights; HPXML has one average ceiling height for the house.")
    _add(construction, "AverageCeilingHeight", room_volume / cfa if cfa else 8.0)
    occupants = sum(r.occupants for r in bldg.rooms)
    _add(construction, "NumberofBedrooms", max(1, round(occupants) - 1))
    note("The number of bedrooms is a placeholder (occupants minus one); design loads use the occupants written "
         "for each room.")
    _add(construction, "ConditionedFloorArea", cfa)
    _add(construction, "ConditionedBuildingVolume", _building_volume(bldg, room_volume))

    sizing = _add(_add(summary, "extension"), "HVACSizingControl")
    mj = _add(sizing, "ManualJInputs")
    _add(mj, "HeatingDesignTemperature", c.heating_design_temp_f)
    _add(mj, "CoolingDesignTemperature", c.cooling_design_temp_f)
    _add(mj, "DailyTemperatureRange", c.daily_temp_range)
    _add(mj, "HeatingSetpoint", c.heating_setpoint_f)
    _add(mj, "CoolingSetpoint", c.cooling_setpoint_f)
    _add(mj, "HumidityDifference", c.humidity_difference_grains)
    _add(mj, "HumiditySetpoint", c.humidity_setpoint_frac)
    if inf is not None:
        _add(mj, "InfiltrationShieldingClass", inf.shielding_class)
        _add(mj, "InfiltrationMethod", "blower door" if inf.method == "blower_door" else "default infiltration table")

    climate = _add(details, "ClimateandRiskZones")
    station = _add(climate, "WeatherStation")
    _add(station, "SystemIdentifier", id=xml_id("weather", "WeatherStation"))
    source = housefile.weather_source(h.get("location", {}))
    epw = (source or {}).get("source_file")
    _add(station, "Name", (source or {}).get("city") or epw or "design conditions entered by hand")
    if epw:
        _add(_add(station, "extension"), "EPWFilePath", epw)
    else:
        note("No weather file is named. Other HPXML tools need an EPW weather file; "
             "the design temperatures entered are written, but outdoor humidity and ground temperatures come from the weather file.")
    _add(building.find("Site"), "GeoLocation")
    geo = building.find("Site/GeoLocation")
    _add(geo, "Latitude", c.latitude_deg)
    if source and source.get("longitude_deg"):
        _add(geo, "Longitude", source["longitude_deg"])
    _add(building.find("Site"), "Elevation", c.elevation_ft)

    # --- zones and spaces --------------------------------------------------------------
    zones_el = _add(details, "Zones")
    zone_ids = {}
    for z in bldg.zones:
        zone_el = _add(zones_el, "Zone")
        zone_ids[z.id] = xml_id("zone", z.id)
        _add(zone_el, "SystemIdentifier", id=zone_ids[z.id])
        _add(zone_el, "ZoneType", "conditioned")
        if z.heating_setpoint_f is not None or z.cooling_setpoint_f is not None:
            note(f'Zone "{z.id}" has its own setpoints; HPXML uses the house setpoints for design loads.')
        spaces_el = _add(zone_el, "Spaces")
        for r in bldg.zone_rooms(z.id):
            space = _add(spaces_el, "Space")
            _add(space, "SystemIdentifier", id=xml_id("room", r.id))
            if r.floor_area_ft2 <= 0:
                note(f'Room "{r.id}" has no floor area; HPXML needs some, so 1 ft2 is written.')
            _add(space, "FloorArea", r.floor_area_ft2 if r.floor_area_ft2 > 0 else 1.0)
            inputs = _add(_add(space, "extension"), "ManualJInputs")
            _add(inputs, "InternalLoadsSensible", r.internal_sensible_btuh + r.equipment_sensible_btuh)
            latent = r.internal_latent_btuh + r.equipment_latent_btuh
            if latent < 0:
                note(f'Room "{r.id}": moisture removed by equipment is left out (HPXML internal gains cannot be '
                     "negative), so the other tool's latent load will be higher.")
            _add(inputs, "InternalLoadsLatent", max(latent, 0.0))
            _add(inputs, "NumberofOccupants", r.occupants)
            if r.equipment_sensible_btuh or r.equipment_latent_btuh:
                note(f'Room "{r.id}": equipment heat is added to the room\'s internal gains (HPXML has no separate line).')
            if r.infiltration_share is not None:
                note("Rooms' shares of air leakage are not in HPXML; the other tool shares leakage by exposed wall area.")

    # Unconditioned spaces get zones of their own, so surfaces in them can name their space.
    buffer_space_ids = {}
    for b in bldg.buffer_spaces:
        if b.kind == "weighted" or buffer_location[b.id] in [buffer_location[x] for x in buffer_space_ids]:
            continue
        area = (sum(sl.area_ft2 for sl in bldg.slabs if sl.inside == b.id)
                or sum(f.area_ft2 for f in bldg.floors if b.id in (f.inside, f.outside))
                or sum(r.area_ft2 for r in bldg.roofs if r.inside == b.id) or 1.0)
        zone_el = _add(zones_el, "Zone")
        _add(zone_el, "SystemIdentifier", id=xml_id("zone", b.id + "_zone"))
        _add(zone_el, "ZoneType", "unconditioned")
        space = _add(_add(zone_el, "Spaces"), "Space")
        buffer_space_ids[b.id] = xml_id("space", b.id)
        _add(space, "SystemIdentifier", id=buffer_space_ids[b.id])
        _add(space, "FloorArea", area)

    # --- enclosure -----------------------------------------------------------------------
    enclosure = _add(details, "Enclosure")
    if inf is not None:
        _write_infiltration(_add(enclosure, "AirInfiltration"), inf, bldg, room_volume, xml_id, note)

    attics = [b for b in bldg.buffer_spaces if b.kind == "attic_vented" and (b.vent_sla or b.vent_ach)]
    if attics:
        attics_el = _add(enclosure, "Attics")
        for b in attics[:1]:
            attic = _add(attics_el, "Attic")
            _add(attic, "SystemIdentifier", id=xml_id("attic", b.id))
            _add(_add(_add(attic, "AtticType"), "Attic"), "Vented", True)
            rate = _add(attic, "VentilationRate")
            _add(rate, "UnitofMeasure", "SLA" if b.vent_sla else "ACHnatural")
            _add(rate, "Value", b.vent_sla or b.vent_ach)
    crawls = [b for b in bldg.buffer_spaces if b.kind == "crawlspace_vented" and b.vent_sla]
    if crawls:
        fnds = _add(enclosure, "Foundations")
        for b in crawls[:1]:
            fnd = _add(fnds, "Foundation")
            _add(fnd, "SystemIdentifier", id=xml_id("foundation", b.id))
            _add(_add(_add(fnd, "FoundationType"), "Crawlspace"), "Vented", True)
            rate = _add(fnd, "VentilationRate")
            _add(rate, "UnitofMeasure", "SLA")
            _add(rate, "Value", b.vent_sla)

    between_zones: list[str] = []

    def sides(s):
        """(interior ref, exterior ref) with the conditioned room inside, or None for a partition between rooms."""
        inside, outside = s.inside, s.outside
        if bldg.is_room(outside) and not bldg.is_room(inside):
            inside, outside = outside, inside
        if bldg.is_room(inside) and bldg.is_room(outside):
            if bldg.room(inside).zone != bldg.room(outside).zone:
                between_zones.append(s.id)
            return None
        if inside == outside:
            outside = M.ADIABATIC
        return inside, outside

    def attach(el, interior_ref):
        if bldg.is_room(interior_ref):
            _add(el, "AttachedToSpace", idref=xml_id("room", interior_ref))
        elif interior_ref in buffer_space_ids:
            _add(el, "AttachedToSpace", idref=buffer_space_ids[interior_ref])

    def adjacency(el, inside, outside, exterior=True):
        if exterior:
            _add(el, "ExteriorAdjacentTo", location(outside))
        _add(el, "InteriorAdjacentTo", location(inside))

    def insulation(el, surface_id, r_value):
        ins = _add(el, "Insulation")
        _add(ins, "SystemIdentifier", id=xml_id("insulation", surface_id))
        _add(ins, "AssemblyEffectiveRValue", r_value)

    written_walls = set()
    roofs_el = None
    for r in bldg.roofs:
        roofs_el = roofs_el if roofs_el is not None else _add(enclosure, "Roofs")
        el = _add(roofs_el, "Roof")
        _add(el, "SystemIdentifier", id=xml_id("surface", r.id))
        attach(el, r.inside)
        _add(el, "InteriorAdjacentTo", location(r.inside))
        _add(el, "Area", r.area_ft2)
        _add(el, "RoofType", ROOF_TYPES[r.roof_type])
        _add(el, "RoofColor", r.roof_color.replace("_", " "))
        _add(el, "Pitch", r.pitch)
        _add(el, "RadiantBarrier", r.radiant_barrier)
        if r.radiant_barrier:
            _add(el, "RadiantBarrierGrade", 1)
        insulation(el, r.id, r.r)

    groups = {"RimJoists": [w for w in bldg.walls if w.is_rim_joist], "Walls": [w for w in bldg.walls if not w.is_rim_joist]}
    for group, walls in groups.items():
        if not walls:
            continue
        group_el = None
        for w in walls:
            s = sides(w)
            if s is None:
                continue
            group_el = group_el if group_el is not None else _add(enclosure, group)
            el = _add(group_el, group[:-1])
            _add(el, "SystemIdentifier", id=xml_id("surface", w.id))
            attach(el, s[0])
            adjacency(el, *s)
            if group == "Walls":
                _add(_add(el, "WallType"), WALL_TYPES[w.wall_type])
            _add(el, "Area", w.area_ft2)
            if s[1] == M.OUTSIDE:
                _add(el, "Siding", {"brick": "brick veneer", "stone": "stone veneer"}.get(w.siding, "wood siding"))
                _add(el, "SolarAbsorptance", w.solar_absorptance)
                _add(el, "Emittance", 0.9)
            insulation(el, w.id, w.r)
            written_walls.add(w.id)

    if bldg.foundation_walls:
        fws = None
        for fw in bldg.foundation_walls:
            s = sides(fw)
            if s is None:
                continue
            fws = fws if fws is not None else _add(enclosure, "FoundationWalls")
            el = _add(fws, "FoundationWall")
            _add(el, "SystemIdentifier", id=xml_id("surface", fw.id))
            attach(el, s[0])
            adjacency(el, *s)
            _add(el, "Type", FOUNDATION_WALL_TYPES[fw.wall_type])
            if fw.length_ft is not None:
                _add(el, "Length", fw.length_ft)
            _add(el, "Height", fw.height_ft)
            _add(el, "Area", fw.area_ft2)
            if fw.azimuth_deg is not None:
                _add(el, "Azimuth", round(fw.azimuth_deg) % 360)
            _add(el, "Thickness", fw.thickness_in)
            _add(el, "DepthBelowGrade", fw.depth_below_grade_ft)
            ins = _add(el, "Insulation")
            _add(ins, "SystemIdentifier", id=xml_id("insulation", fw.id))
            if fw.r_value is not None:
                _add(ins, "AssemblyEffectiveRValue", fw.r_value)
            else:
                for kind, prefix in (("continuous - interior", "insulation_interior"),
                                     ("continuous - exterior", "insulation_exterior")):
                    layer = _add(ins, "Layer")
                    _add(layer, "InstallationType", kind)
                    _add(layer, "NominalRValue", getattr(fw, prefix + "_r"))
                    _add(layer, "DistanceToTopOfInsulation", getattr(fw, prefix + "_top_ft"))
                    _add(layer, "DistanceToBottomOfInsulation", getattr(fw, prefix + "_bottom_ft"))
            written_walls.add(fw.id)

    floors_el = None
    for f in bldg.floors:
        s = sides(f)
        if s is None:
            continue
        floors_el = floors_el if floors_el is not None else _add(enclosure, "Floors")
        el = _add(floors_el, "Floor")
        _add(el, "SystemIdentifier", id=xml_id("surface", f.id))
        attach(el, s[0])
        adjacency(el, *s)
        _add(el, "FloorOrCeiling", "ceiling" if f.is_ceiling else "floor")
        _add(_add(el, "FloorType"), "WoodFrame")
        _add(el, "Area", f.area_ft2)
        insulation(el, f.id, f.r)

    slabs_el = None
    for sl in bldg.slabs:
        if sl.outside != M.GROUND:
            note(f'Slab "{sl.id}" is not on the ground; HPXML slabs always are.')
        slabs_el = slabs_el if slabs_el is not None else _add(enclosure, "Slabs")
        el = _add(slabs_el, "Slab")
        _add(el, "SystemIdentifier", id=xml_id("surface", sl.id))
        attach(el, sl.inside)
        _add(el, "InteriorAdjacentTo", location(sl.inside))
        _add(el, "Area", sl.area_ft2)
        _add(el, "Thickness", sl.thickness_in)
        _add(el, "ExposedPerimeter", sl.exposed_perimeter_ft)
        per = _add(el, "PerimeterInsulation")
        _add(per, "SystemIdentifier", id=xml_id("insulation", sl.id + "_perimeter"))
        layer = _add(per, "Layer")
        _add(layer, "NominalRValue", sl.perimeter_insulation_r)
        _add(layer, "InsulationDepth", sl.perimeter_insulation_depth_ft)
        if sl.exterior_horizontal_insulation_r or sl.exterior_horizontal_insulation_width_ft:
            ext = _add(el, "ExteriorHorizontalInsulation")
            _add(ext, "SystemIdentifier", id=xml_id("insulation", sl.id + "_exterior_horizontal"))
            layer = _add(ext, "Layer")
            _add(layer, "NominalRValue", sl.exterior_horizontal_insulation_r)
            _add(layer, "InsulationWidth", sl.exterior_horizontal_insulation_width_ft)
            _add(layer, "InsulationDepthBelowGrade", sl.exterior_horizontal_insulation_depth_below_grade_ft)
        under = _add(el, "UnderSlabInsulation")
        _add(under, "SystemIdentifier", id=xml_id("insulation", sl.id + "_under"))
        layer = _add(under, "Layer")
        _add(layer, "NominalRValue", sl.under_slab_insulation_r)
        if sl.under_slab_insulation_spans_slab:
            _add(layer, "InsulationSpansEntireSlab", True)
        else:
            _add(layer, "InsulationWidth", sl.under_slab_insulation_width_ft)
        ext_el = _add(el, "extension")
        _add(ext_el, "CarpetFraction", 0.0)
        _add(ext_el, "CarpetRValue", 0.0)

    inner_windows: list[str] = []
    windows = [w for w in bldg.windows if w.wall in written_walls]
    if windows:
        windows_el = _add(enclosure, "Windows")
        for w in windows:
            wall = bldg.wall_by_id(w.wall)
            if {location(wall.inside), location(wall.outside)}.isdisjoint({"outside", "ground"}):
                inner_windows.append(w.id)
            _write_window(_add(windows_el, "Window"), w, xml_id)
    if bldg.skylights:
        sk_el = _add(enclosure, "Skylights")
        for sk in bldg.skylights:
            _write_skylight(_add(sk_el, "Skylight"), sk, xml_id)
    doors = [d for d in bldg.doors if d.wall in written_walls]
    if doors:
        doors_el = _add(enclosure, "Doors")
        for d in doors:
            el = _add(doors_el, "Door")
            _add(el, "SystemIdentifier", id=xml_id("opening", d.id))
            _add(el, "AttachedToWall", idref=xml_id("surface", d.wall))
            _add(el, "Area", d.area_ft2)
            _add(el, "RValue", d.r_value)

    if between_zones:
        note("Surfaces between rooms in different zones are left out, so heat moving between zones is not "
             f"carried: {', '.join(between_zones)}.")
    if inner_windows:
        note("These windows are in walls to an unconditioned space. RightTon counts their load; OpenStudio-HPXML "
             f"does not: {', '.join(inner_windows)}.")

    # --- systems -----------------------------------------------------------------------
    systems = _add(details, "Systems")
    _write_hvac(systems, bldg, h, xml_id, zone_ids, location, note)
    if bldg.ventilation_fans:
        fans = _add(_add(systems, "MechanicalVentilation"), "VentilationFans")
        for i, fan in enumerate(bldg.ventilation_fans, start=1):
            el = _add(fans, "VentilationFan")
            _add(el, "SystemIdentifier", id=xml_id("fan", f"VentilationFan{i}"))
            _add(el, "FanType", FAN_TYPES[fan.fan_type])
            _add(el, "RatedFlowRate", fan.flow_cfm)
            _add(el, "HoursInOperation", 24.0)
            _add(el, "UsedForWholeBuildingVentilation", True)
            if fan.fan_type in ("erv", "hrv"):
                _add(el, "SensibleRecoveryEfficiency", fan.sensible_effectiveness)
                if fan.fan_type == "erv":
                    _add(el, "TotalRecoveryEfficiency", min(fan.sensible_effectiveness + fan.latent_effectiveness, 1.0))
                note("ERV/HRV recovery is written as the rated recovery efficiency; HPXML tools adjust "
                     "rated values, so their result can differ from RightTon's.")
            _add(el, "FanPower", 0.0)
    misc = _add(details, "MiscLoads")
    plug = _add(misc, "PlugLoad")
    _add(plug, "SystemIdentifier", id=xml_id("plug", "PlugLoadOther"))
    _add(plug, "PlugLoadType", "other")
    if inf is not None and inf.has_fireplace:
        fuel = _add(misc, "FuelLoad")
        _add(fuel, "SystemIdentifier", id=xml_id("fuel", "Fireplace"))
        _add(fuel, "FuelLoadType", "fireplace")
        _add(fuel, "FuelType", "wood")
    if systems.find("*") is None:
        details.remove(systems)

    ET.indent(root)
    text = ET.tostring(root, encoding="unicode", xml_declaration=False)
    return "<?xml version='1.0' encoding='UTF-8'?>\n" + text + "\n", notes


def _building_volume(bldg: M.Building, room_volume: float) -> float:
    """ConditionedBuildingVolume that gives the same above-grade volume when an HPXML tool subtracts the
    below-grade part of a conditioned basement (HPXML::Building#above_grade_conditioned_volume)."""
    inf = bldg.infiltration
    if inf is None or inf.method == "blower_door":
        return room_volume
    target = bldg.above_grade_volume_ft3
    if target is None:
        target = bldg.room_volume_ft3(above_grade_only=True)
    walls = [fw for fw in bldg.foundation_walls if fw.outside == M.GROUND and bldg.is_room(fw.inside)
             and bldg.room(fw.inside).below_grade]
    floor_area = sum(s.area_ft2 for s in bldg.slabs if bldg.is_room(s.inside) and bldg.room(s.inside).below_grade)
    if floor_area > 0 and walls:
        perimeter = sum(fw.area_ft2 / fw.height_ft for fw in walls)
        target += sum(fw.depth_below_grade_ft * fw.area_ft2 / fw.height_ft for fw in walls) / perimeter * floor_area
    return target


def _write_infiltration(parent, inf: M.Infiltration, bldg, room_volume, xml_id, note):
    m = _add(parent, "AirInfiltrationMeasurement")
    _add(m, "SystemIdentifier", id=xml_id("infiltration", "AirInfiltrationMeasurement1"))
    attached = bldg.facility_type != "single_family_detached"
    if attached:
        _add(m, "TypeOfInfiltrationLeakage", "unit total")
    if inf.method != "blower_door":
        _add(m, "LeakinessDescription", inf.leakiness.replace("_", " "))
        return
    volume = inf.volume_ft3 if inf.volume_ft3 is not None else room_volume
    if inf.ach50 is not None or inf.cfm50 is not None:
        _add(m, "HousePressure", inf.house_pressure_pa)
    if inf.ach50 is not None or inf.cfm50 is not None or inf.natural_ach is not None:
        leak = _add(m, "BuildingAirLeakage")
        if inf.ach50 is not None:
            _add(leak, "UnitofMeasure", "ACH")
            _add(leak, "AirLeakage", inf.ach50)
        elif inf.cfm50 is not None:
            _add(leak, "UnitofMeasure", "CFM")
            _add(leak, "AirLeakage", inf.cfm50)
        else:
            _add(leak, "UnitofMeasure", "ACHnatural")
            _add(leak, "AirLeakage", inf.natural_ach)
    elif inf.ela_in2 is not None:
        _add(m, "EffectiveLeakageArea", inf.ela_in2)
    elif inf.sla is not None:
        _add(m, "EffectiveLeakageArea", inf.sla * bldg.cfa_ft2 * 144.0)
    _add(m, "InfiltrationVolume", volume)
    if inf.height_ft is not None:
        _add(m, "InfiltrationHeight", inf.height_ft)
    if attached:
        _add(_add(m, "extension"), "Aext", inf.exterior_fraction)
    elif inf.exterior_fraction != 1.0:
        note("The share of leakage to outdoors applies only to attached homes in HPXML; it is not written.")


def _write_window(el, w: M.Window, xml_id):
    _add(el, "SystemIdentifier", id=xml_id("opening", w.id))
    _add(el, "Area", w.area_ft2)
    _add(el, "Azimuth", round(w.azimuth_deg) % 360)
    if w.glass_layers:
        _add(el, "GlassLayers", GLASS_LAYERS[w.glass_layers])
        _add(el, "GlassType", GLASS_TYPES[w.glass_type or "clear"])
    _add(el, "UFactor", w.u_factor)
    _add(el, "SHGC", w.shgc)
    if w.exterior_shading_type or w.exterior_shading_coefficient is not None:
        ext = _add(el, "ExteriorShading")
        _add(ext, "SystemIdentifier", id=xml_id("shade", w.id + "_exterior"))
        _add(ext, "Type", {"solar_screens": "solar screens", "solar_film": "solar film"}.get(
            w.exterior_shading_type, "other"))
        if w.exterior_shading_coefficient is not None:
            _add(ext, "SummerShadingCoefficient", w.exterior_shading_coefficient)
    shade = _add(el, "InteriorShading")
    _add(shade, "SystemIdentifier", id=xml_id("shade", w.id + "_interior"))
    if w.interior_shading_type in (None, "other"):
        _add(shade, "Type", "other")
        _add(shade, "SummerShadingCoefficient", w.interior_shading_coefficient)
    elif w.interior_shading_type == "none":
        _add(shade, "Type", "not present")
    else:
        _add(shade, "Type", w.interior_shading_type.replace("_", " "))
        if "blinds" in w.interior_shading_type:
            _add(shade, "BlindsSummerClosedOrOpen", w.blinds_position.replace("_", " "))
        _add(shade, "SummerFractionCovered", w.interior_shading_coverage)
    if w.insect_screen:
        screen = _add(el, "InsectScreen")
        _add(screen, "SystemIdentifier", id=xml_id("screen", w.id))
        _add(screen, "Location", w.insect_screen)
        _add(screen, "SummerFractionCovered", w.insect_screen_coverage)
    if w.storm:
        storm = _add(el, "StormWindow")
        _add(storm, "SystemIdentifier", id=xml_id("storm", w.id))
        _add(storm, "GlassType", {"clear": "clear", "low_e": "low-e"}[w.storm])
    if w.overhang_depth_ft:
        oh = _add(el, "Overhangs")
        _add(oh, "Depth", w.overhang_depth_ft)
        _add(oh, "DistanceToTopOfWindow", w.overhang_to_window_top_ft)
        _add(oh, "DistanceToBottomOfWindow", w.overhang_to_window_bottom_ft)
    _add(el, "FractionOperable", 0.0)
    _add(el, "AttachedToWall", idref=xml_id("surface", w.wall))


def _write_skylight(el, sk: M.Skylight, xml_id):
    _add(el, "SystemIdentifier", id=xml_id("opening", sk.id))
    _add(el, "Area", sk.area_ft2)
    _add(el, "Azimuth", round(sk.azimuth_deg) % 360)
    _add(el, "UFactor", sk.u_factor)
    _add(el, "SHGC", sk.shgc)
    shade = _add(el, "InteriorShading")
    _add(shade, "SystemIdentifier", id=xml_id("shade", sk.id + "_interior"))
    _add(shade, "Type", "other")
    _add(shade, "SummerShadingCoefficient", sk.interior_shading_coefficient)
    if sk.storm:
        storm = _add(el, "StormWindow")
        _add(storm, "SystemIdentifier", id=xml_id("storm", sk.id))
        _add(storm, "GlassType", {"clear": "clear", "low_e": "low-e"}[sk.storm])
    _add(el, "AttachedToRoof", idref=xml_id("surface", sk.roof))
    if sk.ceiling:
        _add(el, "AttachedToFloor", idref=xml_id("surface", sk.ceiling))
    ext = None
    for tag, area, r in (("Curb", sk.curb_area_ft2, sk.curb_r_value), ("Shaft", sk.shaft_area_ft2, sk.shaft_r_value)):
        if area is not None and r is not None:
            ext = ext if ext is not None else _add(el, "extension")
            part = _add(ext, tag)
            _add(part, "Area", area)
            _add(part, "AssemblyEffectiveRValue", r)


def _write_hvac(systems_el, bldg, h, xml_id, zone_ids, location, note):
    """Heating and cooling equipment and its distribution, one set per RightTon system."""
    if not bldg.distribution_systems:
        return
    kinds = {s["id"]: s for s in h.get("hvac", {}).get("systems", [])}
    hvac = _add(systems_el, "HVAC")
    plant = _add(hvac, "HVACPlant")
    heating_els, cooling_els, pump_els, dist_els = [], [], [], []
    cfa_total = bldg.cfa_ft2 or 1.0
    placeholders = False
    for i, ds in enumerate(bldg.distribution_systems, start=1):
        sid = ds.id or f"System{i}"
        system = kinds.get(ds.id, {})
        heating = system.get("heating", "furnace" if ds.has_heating else "none")
        cooling = system.get("cooling", "central_ac" if ds.has_cooling else "none")
        share = sum(r.floor_area_ft2 for r in bldg.zone_rooms(ds.zone)) / cfa_total
        share = 1.0 if len(bldg.zones) == 1 else round(share, 6)
        zone_ref = zone_ids[ds.zone]
        dist_id = None
        if ds.ducts or (heating in ("furnace", "heat_pump") or cooling in ("central_ac", "heat_pump")):
            dist_id = xml_id("distribution", sid + "_ducts")
            dist_els.append(("air", dist_id, ds))
        elif heating == "boiler":
            dist_id = xml_id("distribution", sid + "_hydronic")
            dist_els.append(("hydronic", dist_id, ds))
        if heating == "other" or cooling == "other":
            note(f'System "{sid}": "other" equipment is written as a furnace or central air conditioner.')
        placeholders = True
        if heating == "heat_pump" or (cooling == "heat_pump"):
            pump_els.append((sid, zone_ref, dist_id, heating == "heat_pump", cooling == "heat_pump", share))
            if cooling not in ("heat_pump", "none"):
                cooling_els.append((sid, zone_ref, dist_id, cooling, share))
            if heating not in ("heat_pump", "none"):
                heating_els.append((sid, zone_ref, dist_id, heating, share))
        else:
            if heating != "none":
                heating_els.append((sid, zone_ref, dist_id, heating, share))
            if cooling != "none":
                cooling_els.append((sid, zone_ref, dist_id if cooling != "mini_split" else None, cooling, share))
        heat_default = 360.0 if heating == "heat_pump" else 240.0
        if abs(ds.heating_cfm_per_ton - heat_default) > 1e-6 or abs(ds.cooling_cfm_per_ton - 360.0) > 1e-6:
            note(f'System "{sid}": the airflow per ton you set is not written; other tools use their own '
                 "(which changes duct loads).")
        if ds.supply_rooms:
            note("Supply registers by room are not in HPXML.")

    for sid, zone_ref, dist_id, kind, share in heating_els:
        el = _add(plant, "HeatingSystem")
        _add(el, "SystemIdentifier", id=xml_id("heating", sid + "_heating"))
        _add(el, "AttachedToZone", idref=zone_ref)
        if dist_id is not None and kind in ("furnace", "boiler", "other"):
            _add(el, "DistributionSystem", idref=dist_id)
        hst = _add(el, "HeatingSystemType")
        if kind == "boiler":
            _add(hst, "Boiler")
        elif kind == "electric_resistance":
            _add(_add(hst, "ElectricResistance"), "ElectricDistribution", "baseboard")
        else:
            _add(hst, "Furnace")
        _add(el, "HeatingSystemFuel", "electricity" if kind == "electric_resistance" else "natural gas")
        eff = _add(el, "AnnualHeatingEfficiency")
        _add(eff, "Units", "Percent" if kind == "electric_resistance" else "AFUE")
        _add(eff, "Value", 1.0 if kind == "electric_resistance" else 0.92)
        _add(el, "FractionHeatLoadServed", share)
    for sid, zone_ref, dist_id, kind, share in cooling_els:
        el = _add(plant, "CoolingSystem")
        _add(el, "SystemIdentifier", id=xml_id("cooling", sid + "_cooling"))
        _add(el, "AttachedToZone", idref=zone_ref)
        if dist_id is not None:
            _add(el, "DistributionSystem", idref=dist_id)
        _add(el, "CoolingSystemType", "mini-split" if kind == "mini_split" else "central air conditioner")
        _add(el, "CoolingSystemFuel", "electricity")
        _add(el, "CompressorType", "variable speed" if kind == "mini_split" else "single stage")
        _add(el, "FractionCoolLoadServed", share)
        eff = _add(el, "AnnualCoolingEfficiency")
        _add(eff, "Units", "SEER2")
        _add(eff, "Value", 14.3)
    for sid, zone_ref, dist_id, heats, cools, share in pump_els:
        el = _add(plant, "HeatPump")
        _add(el, "SystemIdentifier", id=xml_id("heat_pump", sid + "_heat_pump"))
        _add(el, "AttachedToZone", idref=zone_ref)
        if dist_id is not None:
            _add(el, "DistributionSystem", idref=dist_id)
        _add(el, "HeatPumpType", "air-to-air")
        _add(el, "HeatPumpFuel", "electricity")
        _add(el, "CompressorType", "single stage")
        _add(el, "FractionHeatLoadServed", share if heats else 0.0)
        _add(el, "FractionCoolLoadServed", share if cools else 0.0)
        eff = _add(el, "AnnualCoolingEfficiency")
        _add(eff, "Units", "SEER2")
        _add(eff, "Value", 14.3)
        eff = _add(el, "AnnualHeatingEfficiency")
        _add(eff, "Units", "HSPF2")
        _add(eff, "Value", 7.5)
    if placeholders:
        note("Equipment fuel, efficiency and capacity are placeholders (they do not change design loads); "
             "set them in the other tool before running an energy model.")

    control = _add(hvac, "HVACControl")
    _add(control, "SystemIdentifier", id=xml_id("control", "HVACControl1"))
    _add(control, "SetpointTempHeatingSeason", bldg.conditions.heating_setpoint_f)
    _add(control, "SetpointTempCoolingSeason", bldg.conditions.cooling_setpoint_f)

    for kind, dist_id, ds in dist_els:
        el = _add(hvac, "HVACDistribution")
        _add(el, "SystemIdentifier", id=dist_id)
        dtype = _add(el, "DistributionSystemType")
        if kind == "hydronic":
            hyd = _add(dtype, "HydronicDistribution")
            radiant = bldg.zone(ds.zone).has_radiant_floor
            _add(hyd, "HydronicDistributionType", "radiant floor" if radiant else "baseboard")
            if ds.piping_btuh:
                _add(_add(_add(hyd, "extension"), "ManualJInputs"), "HotWaterPipingBtuh", ds.piping_btuh)
            continue
        air = _add(dtype, "AirDistribution")
        _add(air, "AirDistributionType", "regular velocity")
        for duct_type, value in (("supply", ds.supply_leakage), ("return", ds.return_leakage)):
            m = _add(air, "DuctLeakageMeasurement")
            _add(m, "DuctType", duct_type)
            leak = _add(m, "DuctLeakage")
            _add(leak, "Units", LEAKAGE_UNITS[ds.leakage_units])
            _add(leak, "Value", value)
            _add(leak, "TotalOrToOutside", "to outside")
        for j, duct in enumerate(ds.ducts, start=1):
            d = _add(air, "Ducts")
            _add(d, "SystemIdentifier", id=xml_id("duct", f"{dist_id}_{j}"))
            _add(d, "DuctType", duct.duct_type)
            _add(d, "DuctEffectiveRValue", duct.effective_r_value)
            _add(d, "DuctLocation", location(duct.location))
            _add(d, "DuctSurfaceArea", duct.surface_area_ft2 * duct.area_multiplier)
        if ds.blower_heat_btuh:
            _add(_add(_add(air, "extension"), "ManualJInputs"), "BlowerFanHeatBtuh", ds.blower_heat_btuh)
        if ds.piping_btuh:
            note("Hydronic piping loss on an air system is not written.")
        _add(el, "ConditionedFloorAreaServed", sum(r.floor_area_ft2 for r in bldg.zone_rooms(ds.zone)))


if __name__ == "__main__":
    import sys

    if len(sys.argv) not in (2, 3):
        sys.exit("usage: python -m rightton.hpxml_export HOUSE_FILE [SCENARIO_ID] > house.xml")
    text, notes = export(housefile.load(sys.argv[1]), sys.argv[2] if len(sys.argv) == 3 else None)
    sys.stdout.write(text)
    for n in notes:
        print("note:", n, file=sys.stderr)
