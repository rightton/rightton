"""Check RightTon's HPXML export against the HPXML schema and OpenStudio-HPXML's input rules.

The schema files are not kept in this repository. Download them from
https://github.com/NREL/OpenStudio-HPXML (``HPXMLtoOpenStudio/resources/hpxml_schema/HPXML.xsd``
with the files it includes, and ``HPXMLtoOpenStudio/resources/hpxml_schematron/EPvalidator.sch``)
into one folder, then run:

    python tools/check_hpxml.py SCHEMA_DIR [house files...]

Needs lxml (pip install lxml). With no house files, checks every example.
"""

import sys
from pathlib import Path

from lxml import etree, isoschematron

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "core"))
from rightton import housefile, hpxml_export  # noqa: E402


def main(schema_dir, paths):
    schema_dir = Path(schema_dir)
    xsd = etree.XMLSchema(etree.parse(str(schema_dir / "HPXML.xsd")))
    sch_file = next((schema_dir / n for n in ("EPvalidator.sch", "EPvalidator.xml") if (schema_dir / n).exists()), None)
    sch = isoschematron.Schematron(etree.parse(str(sch_file)), store_report=True) if sch_file else None
    paths = paths or sorted(p for p in (ROOT / "examples").glob("*.rtn.*") if not p.name.endswith(".yaml")
                            or not (ROOT / "examples" / p.name.replace(".yaml", ".json")).exists())
    failed = False
    for path in paths:
        text, notes = hpxml_export.export(housefile.load(path))
        doc = etree.fromstring(text.encode())
        problems = []
        if not xsd.validate(doc):
            problems += [f"schema: line {e.line}: {e.message}" for e in xsd.error_log]
        if sch is not None and not sch.validate(doc):
            report = sch.validation_report
            ns = {"svrl": "http://purl.oclc.org/dsdl/svrl"}
            for f in report.findall(".//svrl:failed-assert", ns):
                problems.append(f"rules: {f.get('location')}: {''.join(f.itertext()).strip()}")
        print(f"{Path(path).name}: {'ok' if not problems else 'FAILED'} ({len(notes)} notes)")
        for p in problems:
            print("   ", p)
        failed |= bool(problems)
    return 1 if failed else 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1], sys.argv[2:]))
