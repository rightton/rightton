// Printable report for a contractor: one page per screen, prints (or saves as PDF) from the browser.
// Every number comes from the Python core; this file only lays them out.
import { useEffect, useState } from "react";
import { engine, type AssemblyResult, type ResolvedLocation } from "../engine";
import { fmt, humanize, pretty } from "../schemaUtil";
import type { CalcOutput, Library, Obj, Ranges } from "../types";
import { Airflow, Bars, comps, Confidence, Guidance, Headline, MODES, RangeCard } from "./Results";
import { WallSection } from "./WallSection";

const ORIGIN: Record<string, string> = { entered: "entered", station: "weather station", weather_file: "weather file", default: "RightTon default", missing: "missing" };

export function Report({ out, ranges, house, lib }: { out: CalcOutput | null; ranges: Ranges | null; house: Obj; lib: Library }) {
  const [loc, setLoc] = useState<ResolvedLocation | null>(null);
  const [asm, setAsm] = useState<Record<string, AssemblyResult>>({});
  const assemblies = ((house.assemblies as Obj[]) ?? []);
  const key = JSON.stringify([house.location, house.assemblies]);
  useEffect(() => {
    let live = true;
    engine.location(house).then((r) => live && setLoc(r)).catch(() => undefined);
    Promise.all(assemblies.map((a) => engine.assembly(a).then((r) => [a.id as string, r] as const).catch(() => null)))
      .then((rs) => live && setAsm(Object.fromEntries(rs.filter((x): x is readonly [string, AssemblyResult] => x !== null))));
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  if (!out?.baseline) return <div className="card"><h3>No report yet</h3><p className="muted">The report appears once the house calculates without errors (see Check).</p></div>;
  const r = out.baseline;
  const project = (house.project as Obj) ?? {};
  const date = new Date().toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" });
  const shown = (v: unknown) => (typeof v === "number" ? fmt(v, Math.abs(v) < 1 ? 3 : 1) : String(v ?? ""));

  return (
    <div className="report">
      <div className="report-actions">
        <p className="muted">This is the report as it prints. Use your browser’s print dialog to print it or save it as a PDF.</p>
        <button className="btn primary" onClick={() => window.print()}>Print or save as PDF</button>
      </div>

      <header className="report-head">
        <h1>{String(project.name || "House")} — heating and cooling loads</h1>
        <p className="muted">{date} · RightTon · house file format {String(house.format_version ?? "")}</p>
        <p className="disclaimer"><strong>A homeowner planning estimate, not a design for permits or rebates.</strong> Where those require an ACCA-approved load calculation, a contractor must provide one. RightTon is an open-source alternative to Manual J load calculation software, for informational purposes only; it is not affiliated with or approved by ACCA. Manual J® is a registered trademark of ACCA.</p>
        {project.description ? <p>{String(project.description)}</p> : null}
      </header>

      <Headline r={r} ranges={ranges} />
      <Guidance r={r} />

      <section className="card">
        <h3>Design conditions</h3>
        <p className="muted">{loc?.source.kind === "station" ? `Weather station: ${loc.source.name}.` : loc?.source.kind === "weather_file" ? `Weather file: ${loc.source.name}.` : "No weather source; conditions entered by hand."} “Entered” values override the weather source.</p>
        <div className="table-wrap"><table className="data compact">
          <thead><tr><th>Condition</th><th className="n">Value</th><th>From</th></tr></thead>
          <tbody>{(loc?.fields ?? []).map((f) => <tr key={f.key}><td>{humanize(f.key)}</td><td className="n">{shown(f.value)}{f.unit && f.unit !== "frac" ? ` ${f.unit}` : ""}</td><td>{ORIGIN[f.origin]}</td></tr>)}</tbody>
        </table></div>
      </section>

      <section className="card">
        <h3>Where the load comes from</h3>
        <div className="report-bars">
          {MODES.map((m) => <div key={m.key}><h4>{m.label}</h4><Bars items={comps(r.building, m.key)} /></div>)}
        </div>
      </section>

      <section className="card">
        <h3>Room by room</h3>
        <div className="table-wrap"><table className="data compact">
          <thead><tr><th>Room</th><th className="n">Heating</th><th className="n">Cooling, temp.</th><th className="n">Cooling, moisture</th><th className="n">Own peak (temp.)</th></tr></thead>
          <tbody>{r.rooms.map((x) => <tr key={x.id}><td>{x.name}</td><td className="n">{fmt(x.heating_btuh)}</td><td className="n">{fmt(x.cooling_sensible_btuh)}</td><td className="n">{fmt(x.cooling_latent_btuh)}</td><td className="n">{fmt(x.peak_cooling_sensible_btuh)}</td></tr>)}</tbody>
          <tfoot><tr><td>Whole house</td><td className="n">{fmt(r.building.heating_btuh)}</td><td className="n">{fmt(r.building.cooling_sensible_btuh)}</td><td className="n">{fmt(r.building.cooling_latent_btuh)}</td><td /></tr></tfoot>
        </table></div>
        <p className="help">Btu/h. “Own peak” is the room at its own worst hour for sun through windows.</p>
      </section>

      <Airflow r={r} />

      <section className="card">
        <h3>Walls, roofs, floors and openings</h3>
        <div className="table-wrap"><table className="data compact">
          <thead><tr><th>Item</th><th>Room</th><th className="n">Area ft²</th><th className="n">R</th><th className="n">Heating</th><th className="n">Cooling</th></tr></thead>
          <tbody>{r.surfaces.map((s, i) => <tr key={i}><td>{s.name} <span className="muted small">{pretty(s.kind)}</span></td><td>{s.room_name}</td><td className="n">{fmt(s.area_ft2)}</td><td className="n">{s.r_value ? fmt(s.r_value, 1) : ""}</td><td className="n">{fmt(s.heating_btuh)}</td><td className="n">{fmt(s.cooling_btuh)}</td></tr>)}</tbody>
        </table></div>
      </section>

      {assemblies.length > 0 && <section className="card report-assemblies">
        <h3>Assemblies</h3>
        {assemblies.map((a) => {
          const res = asm[a.id as string];
          return (
            <div key={a.id as string} className="report-assembly">
              <h4>{String(a.name || a.id)} <span className="muted small">{pretty(String(a.type ?? ""))}{res?.ok && res.r_value ? ` · R-${fmt(res.r_value, 1)}` : ""}</span></h4>
              {Array.isArray(a.layers) && a.layers.length > 0 ? <WallSection assembly={a} lib={lib} result={res ?? null} /> : <p className="muted small">Entered as a finished R-value.</p>}
            </div>
          );
        })}
      </section>}

      {out.scenarios.length > 0 && <section className="card">
        <h3>Scenarios</h3>
        <div className="table-wrap"><table className="data compact">
          <thead><tr><th>Scenario</th><th className="n">Heating</th><th className="n">Cooling, total</th><th className="n">Tons</th><th className="n">Cost</th></tr></thead>
          <tbody>
            <tr><td>Baseline (the house as it is)</td><td className="n">{fmt(r.building.heating_btuh)}</td><td className="n">{fmt(r.building.cooling_total_btuh)}</td><td className="n">{fmt(r.building.cooling_tons, 2)}</td><td /></tr>
            {out.scenarios.map((s) => s.result
              ? <tr key={s.id}><td>{s.name}{s.description ? <div className="muted small">{s.description}</div> : null}</td><td className="n">{fmt(s.result.building.heating_btuh)}</td><td className="n">{fmt(s.result.building.cooling_total_btuh)}</td><td className="n">{fmt(s.result.building.cooling_tons, 2)}</td><td className="n">{s.cost_usd ? `$${fmt(s.cost_usd)}` : ""}</td></tr>
              : <tr key={s.id}><td>{s.name}</td><td colSpan={4} className="bad-text">{s.error}</td></tr>)}
          </tbody>
        </table></div>
      </section>}

      <RangeCard ranges={ranges} r={r} />
      <Confidence out={out} r={r} />
      {out.issues.length > 0 && <section className="card">
        <h3>Notes from the checker</h3>
        <ul className="issues">{out.issues.map((i, n) => <li key={n} className={i.level}><strong>{i.where}</strong> {i.message}</li>)}</ul>
      </section>}
    </div>
  );
}
