# Next steps

State on 2026-12-13: SPEC.md build priorities 1 to 6 are built, and issues #1 to #9 have been worked
(see "Issues #1 to #9" below; #9 still needs repository settings). `python -m pytest core`,
`python validation/compare.py` (129 snapshot houses, all pass, largest difference 0.00 %) and the browser
end-to-end test (`app/tests/e2e.cjs`, desktop and phone) pass locally. House file format is now 1.3.0
(1.1: `assemblies[].framing`, `glazings`; 1.2: `location.weather_file`; 1.3: `assemblies[].from_preset`); every 1.x file still loads.

## Issues #1 to #9: what is left

- **#9 repository metadata is not set** (left open; "Refs #9"). An agent here cannot change repository
  settings. Someone with admin access: Settings > General > Description: "Free, open-source residential
  heating and cooling load calculator for real (and old) houses. An open-source alternative to Manual J
  load calculation software, for informational purposes only. Not affiliated with or approved by ACCA; Manual J® is a registered trademark
  of ACCA." Topics: `hvac`, `load-calculation`, `manual-j`, `building-science`, `energy-modeling`,
  `heat-pump`, `home-energy`. Whether naming a trademark this way is fine is a legal judgment, not checked.
- **Air spaces are R-1.0 at any thickness** (#3 leftover depth, empty cavities, furring and veneer gaps),
  as in the reference engine (OS-HPXML `Material.AirCavityClosed`, which says it assumes R-1.0 "for all air
  gap configurations since there is no correction for direction of heat flow"). [CONFIRM] Real values
  depend on gap width, heat-flow direction, mean temperature and surface emissivity: roughly flat for
  ordinary (non-foil) vertical gaps of about 3/4 in and up, lower for thin gaps, higher for heat flowing
  down, and much higher with a foil face. Possible improvement: a thickness/direction/emissivity table
  from a citable source, with a check against the reference first, since it uses the flat R-1.0.
- **#4 framing allowance**: derived from the reference engine's framing factors (walls 0.23 / 0.20,
  floors and ceilings 0.13 / 0.10, roofs 0.07); NREL does not cite where those come from, and the
  interpolation between 16 and 24 in and the single roof value are RightTon's choices [CONFIRM]. A share
  calculated from lumber is not varied in the input-confidence ranges (a typed `framing_frac` is).
- **#5**: brick thicknesses (8 and 12 in) are nominal; lime plaster uses the sand-aggregate plaster value
  [CONFIRM].
- **#10 ground-source loop sizing** is recorded in SPEC.md "Later"; not started, by design.

## To put the web app online (needs a repository admin; an agent on a feature branch cannot do it)

1. Merge this branch to `main`.
2. In the repository: Settings > Pages > Build and deployment > Source: **GitHub Actions**.
3. The `pages` workflow (`.github/workflows/pages.yml`) then builds `app/` and publishes it at
   <https://rightton.github.io/rightton/> on every push to `main`. The README already links there.
4. Check the first `pages` run. [CONFIRM] it has not been run yet, so the workflow itself is untested.

## Known gaps, most important first

- **Files saved before format 1.2 that loaded an EPW file** keep the file's values as typed overrides
  (their humidity difference does not follow the cooling setpoint). The Location page says so and loading
  the EPW file again fixes it; there is no automatic conversion.

### Things that affect answers

Done on 2026-11-16 (see the commits and `data/README.md`): the U.S. TMY3 weather-station table (1,018
stations), sourced material values (12 of 14), the roof interior air film by pitch, and input-confidence
load ranges in the core and the results view. What is left in this group:

- **TMYx stations are not in the weather table.** The work item asked for TMYx where TMY3 is missing;
  TMYx is published at climate.onebuilding.org, which the build environment could not reach. Run
  `tools/build_weather_stations.py` on a folder that also holds the TMYx EPW files. [CONFIRM] which
  locations that adds.
- **153 of the 1,018 stations have design temperatures derived from the typical-year hourly data**
  because their EPW file has no ASHRAE design-conditions header (each entry's `design_source` says so).
  Replace them with ASHRAE design values where an open source for those exists.
- **Two material values are still estimates**: loose-fill cellulose and vermiculite (`data/materials.json`,
  marked [CONFIRM]). No source for them could be reached (only GitHub was reachable; energy.gov, ornl.gov
  and similar are blocked there). Any citable open document that lists them will do.
- **The input-confidence ranges are RightTon's judgment** (`data/input_ranges.json`, marked [CONFIRM]):
  how far to move each kind of unmeasured input is not from a published source. Have someone with field
  experience review them. Compass directions are treated as known. Values taken from RightTon's lists
  (glazing presets, material R-values) and nine of the defaults are varied; other defaults (stories,
  duct area rules, vent areas, space heights) are not.
- **The combined range adds effects in quadrature**, as if inputs were independent. It is an indication,
  not a statistical interval, and inputs that move together (all wall areas from one tape measure) will be
  understated.
- **The layer builder is still validated by hand calculation only** (the reference takes finished
  R-values).
- **RightTon-only features have no reference to compare with**: porch as a space, windows facing a
  space, sealed attic as conditioned space, zone-to-zone transfer, equipment heat line, user infiltration
  shares, input-confidence ranges. All are hand-calculation tested; see validation/RESULTS.md.
- **Not ported from the reference**: ERV/HRV rated-efficiency conversion (effectiveness is entered
  directly; [CONFIRM] in `core/rightton/airflow.py`), ventilation through the air handler (CFIS), two
  heating or two cooling systems in one zone, systems serving part of a zone, evaporative coolers,
  tabulated default duct loads.
- **Airflow by room is RightTon's own method** (system cfm per ton x load, shared by room load among rooms
  with a supply register; `core/rightton/room_airflow.py`). The reference has nothing to compare it with.
  Return grilles are still recorded only. Mini-splits get one system airflow shared by room, which is a
  simplification: each indoor unit really has its own. [CONFIRM] with a contractor.

### Format and tools

- **HPXML export** (`core/rightton/hpxml_export.py`, File > Export HPXML in the app) writes the resolved
  engine inputs as HPXML 5.0. Checked: read back by `validation/hpxml_reader.py` it gives the same loads
  for the examples and the 128 usable reference houses (CI test); the examples and all 128 pass
  HPXML.xsd and OpenStudio-HPXML's EPvalidator rules (`tools/check_hpxml.py`, run by hand: the schema
  files are not kept in the repo). The reference engine itself also accepts the exported
  examples and gives RightTon's loads, apart from the noted differences (validation/RESULTS.md, "HPXML
  export run through the reference engine"; `validation/check_export.py` repeats it where OpenStudio is
  installed). What HPXML cannot carry is listed to the user as notes:
  custom airflow per ton, zone-to-zone transfer, per-room ceiling heights, zone setpoints, infiltration
  shares, buffer-space temperature overrides, negative equipment latent heat, temperature-blend spaces in
  detached houses, supply registers. Equipment type/fuel/efficiency, bedrooms and year built are
  placeholders. The app exports the baseline; the core and command line also take a scenario id.
- **The LLM guide was tested once, with one model** (docs/LLM-GUIDE-TEST.md), and edited afterwards
  without a re-test. Not re-tested in the 2026-12-13 session either: only one model is available in the
  agent environment, so a fair test needs someone to paste the guide into other models (and use a harder
  house: two zones, basement, garage).
- **Command line** (`rightton`, `core/rightton/cli.py`, docs/CLI.md) wraps `rightton.api`. Tested once with
  a fresh agent that had only docs/CLI.md and a description of a fictional 1950s ranch house (2026-12-17):
  its file was valid on the first try and it reached loads and a scenario comparison. What it exposed, and
  what was done:
  - **Duct leakage not given was silently taken as zero** (and duct insulation as none), in the app too.
    Now `validate` warns and both show under assumed values (`duct_leakage_when_not_given`,
    `duct_insulation_when_not_given` in data/defaults.json). Since 2026-12-18 the default is 20% of system
    airflow to outside (ResStock mean, a modeling default, not a measurement), split 50/50 supply/return,
    scaled by the share of the ducts outside the conditioned envelope. Still open: varying duct leakage in
    the load ranges (it is not varied now), and checking the ResStock figure against field data (LBNL ResDB
    and LBNL-6378 were not reachable from the build environment) [CONFIRM].
  - **Rooms that do not add up to the house's floor area are not caught**: the format has no total floor
    area to check against. `calculate` now prints the rooms' total and docs/CLI.md tells agents to check
    it. An optional stated total (and a validator warning) would need a format change.
  - **Ready-made assemblies are only five brick walls**; roofs, ceilings and floors have none. Agents build
    everything else from layers.
  - **Floor plan guesses**: the format needs wall lengths by direction and window placement, which a
    spoken description rarely gives. The load ranges do not vary geometry, so their effect is not shown.
  - JSON `stated_inputs` labels values typed without a confidence as `confidence: default`, which reads
    as if they were RightTon defaults (shared with the app).
  - Not re-tested after the fixes, and not tested with other models or agents.
- **The app rewrites number spelling on save** (`8.0` becomes `8`); the data is the same. The Python
  tools round-trip JSON byte for byte.
- **Format converter for a future major version**: nothing needed until 2.0.

### Interface (priority 6 leftovers and priority 7)

- The printable report (Report page) prints through the browser (print or save as PDF). It has no
  page numbers or running header, and long surface tables run over several pages. [CONFIRM] in Safari.
- Assemblies copied from a ready-made preset record `from_preset` (format 1.3) and offer "reset to the
  ready-made version"; an edited copy is never changed automatically.
- Scenario pickers cover air sealing, replacing assemblies, new glazing and storm windows; anything else is
  still a path/value row (e.g. insulating ducts, changing a setpoint, adding a heat pump).
- Scenario load ranges are worked out when a scenario is picked on the Results page (a few seconds each);
  the scenario table and the report show ranges for the baseline only.
- No floor-plan or DXF import (priority 7). `outline_ft` is carried in the format but unused.
- Accessibility has had no audit beyond keyboard focus styles and labels. [CONFIRM] with a screen reader.
- The first load downloads about 15 MB (the Python runtime); it is cached afterwards. No offline
  (service worker) support yet.
- End-to-end test runs in Chromium, Firefox and WebKit (Safari's engine) in CI; only Chromium is run locally
  here. All three passed in CI from commit 8a72c26.

## Housekeeping

- CI (`.github/workflows/tests.yml`) runs the Python tests, the reference snapshot, the generated-docs
  check, example validation, and the app build plus browser test. It failed on GitHub for the first
  house-file commits because PyYAML was not installed there; fixed in the workflow.
- The reference engine (OpenStudio 3.11.0 + OpenStudio-HPXML fb18723) lives outside the repo; it is only
  needed to regenerate the snapshot (`validation/run_reference.sh`, `validation/stress/make_stress_cases.py`).
- After changing the schema or data files: `python tools/gen_format_docs.py`.
