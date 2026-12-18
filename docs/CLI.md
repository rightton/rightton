# RightTon from the command line (for people and AI agents)

The `rightton` command does everything the web app does: check a house file, calculate
heating and cooling loads, compare retrofit scenarios, show load ranges, and export HPXML.
It runs the same Python functions as the app, so the answers are identical.

## Install

From a clone of the repository:

```bash
pip install -e "core[yaml]"
```

That installs the `rightton` command (`python -m rightton` works too, from the `core/`
folder, without installing). It needs Python 3.10 or later; YAML house files need PyYAML
(the `[yaml]` part); JSON files need nothing else.

## The loop

1. **Describe the house in a house file.** `rightton guide` prints the guide to the
   format, written for language models; `rightton schema` prints the JSON Schema. Look up
   ids with `rightton stations`, `rightton presets`, `rightton materials` and
   `rightton glazing`.
2. **Check it:** `rightton validate house.rtn.json`. Each problem says where it is and how
   to fix it. Fix, and run it again until it says `Valid`.
3. **Calculate:** `rightton calculate house.rtn.json`.
4. **Read the assumed values** listed at the end. Each is a RightTon default used because
   the file did not say. Replace them with real values where the person knows them, and
   calculate again.
5. **Compare retrofits** (optional): add `scenarios` to the file, then
   `rightton compare house.rtn.json`.
6. **See how sure the answer is** (optional): `rightton ranges house.rtn.json` gives a
   likely range and the inputs that matter most. Measuring those narrows the range.

## Commands

| Command | What it does |
| --- | --- |
| `validate FILE` | Checks the file; lists every error and warning. |
| `calculate FILE [--scenario ID]` | Loads for the house (or one scenario): totals, largest parts, rooms, equipment sizing range, airflow by room, assumed values. |
| `compare FILE` | Baseline and every scenario, with the change in each load. |
| `ranges FILE [--scenario ID] [--top N]` | Likely load range from unmeasured inputs, most influential inputs first. |
| `location FILE` | Each design condition used, and where it came from (station, weather file, typed, default). |
| `export-hpxml FILE [--scenario ID] [-o OUT]` | The house as HPXML for OpenStudio-HPXML and other tools. Notes on what HPXML cannot carry go to stderr. |
| `stations [WORDS]` | Weather stations matching city, state or id, for `location.weather_station_id`. |
| `presets [WORDS] [--type wall\|roof\|ceiling\|floor]` | Ready-made assemblies and their R-values, for `assemblies[].from_preset`. |
| `materials [WORDS] [--category ID]` | Layer materials with R per inch and their sources. |
| `glazing [WORDS]` | Glazing presets (U-factor, SHGC). |
| `schema` | The house file JSON Schema. |
| `guide [--no-stations]` | The house file guide for language models. `--no-stations` leaves out the 40 KB station list (use `stations` instead). |
| `guide --format` | The full format reference (docs/FORMAT.md, which validator messages and the schema refer to). |
| `guide --cli` | This page. |

`FILE` may be `-` to read the house file from stdin (JSON or YAML).

## For programs

- **`--json`** on any command prints exactly one JSON document on stdout. Text output is for
  people and may change; the JSON fields follow the app's interface (`rightton.api`) and are
  the stable form.
- **stdout** carries results; **stderr** carries problems and notes.
- **Exit codes:** `0` done (warnings allowed); `1` the house file has problems (not valid,
  cannot be calculated or parsed); `2` usage error (bad arguments, file not found, unknown
  scenario id).
- **Never waits for input.**
- `calculate --json` returns `valid`, `issues`, `baseline` (loads for the building, zones,
  rooms, surfaces; `sizing`; `airflow`; `defaults_used`), `scenarios`, `stated_inputs` and
  `notice`. Loads are in Btu/h; airflow in cfm.

## Rules for agents

- **Do not invent measurements.** If the person does not know a value (air leakage, window
  U-factor, insulation), leave it out: RightTon then uses a documented default and lists it
  under assumed values (`defaults_used` in JSON). Tell the person which values were assumed;
  a guessed number hides the uncertainty, a default shows it.
- **Pass the notice on.** Results are a planning estimate for a homeowner, not a design for
  permits or rebates. Every `calculate`, `compare` and `ranges` result carries this as
  `notice`; include it when you report loads.
- **Check the floor area.** `calculate` prints the total floor area of the rooms. If the
  person gave the house's floor area and the rooms do not add up to it, ask about the missing
  area (a hallway, closets, a utility room) rather than leaving it out: loads scale with it, and
  `validate` cannot know the real total.
- **Say which numbers you had to estimate.** The format needs some geometry the person may not
  have given (wall lengths by direction, which room a window is in, foundation wall height).
  Mark such values `confidence: estimated` (see the guide) and tell the person; `ranges`
  shows which inputs move the answer most.
- **Ducts:** if no duct leakage is given, 20% of the system airflow is assumed to leak to outside,
  scaled by the share of the ducts outside the conditioned envelope; `validate` warns and it is listed
  under assumed values. Ask whether a duct leakage-to-outside test was done, and where the ducts run
  (and what share is inside). An attic counts as inside only with insulation at the roof deck and no vents.
- **Fix what `validate` reports, then validate again.** Do not edit numbers just to make a
  warning go away.
- **Report ranges, not just one number**, when inputs were assumed: `rightton ranges`.
- **Privacy.** RightTon keeps house data on the device, but anything you read is sent to
  your model provider. Tell the person before you put a real address or owner name into a
  file; neither is needed (a weather station or city is enough).

## Example

```console
$ rightton validate examples/old-house.rtn.yaml
Valid (6 room(s) in 1 zone(s), 3 space(s), 30 surface(s), 13 opening(s), 7 assemblies, 5 scenario(s)), 0 warning(s).
$ rightton compare examples/old-house.rtn.yaml
                                                   Heating   Change     Cooling   Change    Tons
Baseline                                            41,516               45,796             3.82
Air seal to 9 ACH50                                 37,019   -4,497      42,384   -3,412    3.53
...
```
