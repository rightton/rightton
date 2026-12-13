"""Run RightTon's HPXML export through the reference engine and compare loads.

For each house file: export it (rightton.hpxml_export), run OpenStudio-HPXML on the
exported file (design loads only), and compare the reference engine's loads with
RightTon's loads for the original house file. Differences the export notes predict
(things HPXML cannot carry) are expected; the notes are printed with each house.

Needs OpenStudio 3.11.0 on PATH and a clone of OpenStudio-HPXML (see RESULTS.md).

    python validation/check_export.py /path/to/OpenStudio-HPXML OUT_DIR [house files...]

With no house files, checks the examples.
"""

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / "core"), str(HERE)]

import compare  # noqa: E402
from rightton import engine, housefile, hpxml_export  # noqa: E402


def check(repo: Path, out: Path, path: Path) -> bool:
    name = path.name.split(".rtn.")[0]
    house = housefile.load(path)
    text, notes = hpxml_export.export(house)
    xml = out / f"{name}.xml"
    xml.write_text(text)
    run = subprocess.run(["openstudio", str(repo / "workflow" / "run_simulation.rb"), "-x", str(xml),
                          "--skip-simulation", "-o", str(out / name)], capture_output=True, text=True)
    csv = out / name / "run" / "results_annual.csv"
    if run.returncode != 0 or not csv.exists():
        print(f"== {name}: reference engine FAILED\n{run.stdout[-2000:]}{run.stderr[-2000:]}")
        return False
    loads = engine.calculate(housefile.to_building(house).building).building
    rows, failures, worst_total, worst_component = compare.compare_loads(loads, compare.read_reference_csv(csv))
    print(f"== {name}: largest difference {worst_total:.2%} in a total, {worst_component:.2%} in a component")
    for r in rows:
        if r["name"].endswith("Total") or not r["ok"]:
            print(f"   {r['name']:34s} reference {r['reference']:>9.0f}  RightTon {r['rightton']:>9.0f}"
                  f"  {'ok' if r['ok'] else 'differs'}")
    for n in notes:
        print("   note:", n)
    return not failures


def main(argv) -> int:
    if len(argv) < 2:
        sys.exit(__doc__)
    repo, out = Path(argv[0]).resolve(), Path(argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    paths = [Path(p) for p in argv[2:]] or [ROOT / "examples" / n for n in (
        "nrel-base-house.rtn.json", "llm-written-brick-bungalow.rtn.yaml", "old-house.rtn.json")]
    results = [check(repo, out, p) for p in paths]
    print(f"{sum(results)} of {len(results)} houses within tolerance (differences listed in the notes are expected).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
