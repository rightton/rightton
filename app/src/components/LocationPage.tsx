import { useEffect, useState } from "react";
import { engine, type ResolvedLocation } from "../engine";
import { humanize, isWrapped, resolve, schemaAt } from "../schemaUtil";
import type { Json, Obj } from "../types";
import { Field, QuantityInput, Select, type Ctx } from "./Field";

/** Values written into design_conditions by app versions before format 1.2 carry this source. */
export const EPW_SOURCE_PREFIX = "EPW weather file";
export const isOldEpwEntry = (v: Json | undefined) =>
  isWrapped(v) && String((v as Obj).source ?? "").startsWith(EPW_SOURCE_PREFIX);

const OUTDOOR = ["heating_outdoor_temp_f", "cooling_outdoor_temp_f", "daily_temp_range", "humidity_difference_gr_lb",
  "latitude_deg", "elevation_ft", "cooling_outdoor_humidity_ratio_lb_lb", "annual_average_temp_f",
  "ground_temp_winter_f", "ground_temp_summer_f", "weather_shielding_factor"];
const INDOOR = ["heating_setpoint_f", "cooling_setpoint_f", "cooling_indoor_humidity_frac", "ground_conductivity_btu_hr_ft_f"];
const BASIC = new Set(["heating_outdoor_temp_f", "cooling_outdoor_temp_f", "daily_temp_range", "humidity_difference_gr_lb",
  "latitude_deg", "heating_setpoint_f", "cooling_setpoint_f"]);

function show(v: number | string | null | undefined, unit: string) {
  if (v === null || v === undefined) return "";
  if (typeof v === "string") return v;
  const r = Math.abs(v) < 0.1 && v !== 0 ? v.toPrecision(3) : String(Math.round(v * 100) / 100);
  return unit && unit !== "frac" && unit !== "" ? `${r} ${unit}` : r;
}

export function LocationPage({ ctx, setLoc, pickEpw }: { ctx: Ctx; setLoc: (v: Obj) => void; pickEpw: () => void }) {
  const loc = (ctx.house.location as Obj) ?? {};
  const dc = (loc.design_conditions as Obj) ?? {};
  const wf = loc.weather_file as Obj | undefined;
  const [res, setRes] = useState<ResolvedLocation | null>(null);
  const [more, setMore] = useState(false);
  const key = JSON.stringify(loc);
  useEffect(() => {
    let live = true;
    const t = setTimeout(() => engine.location({ location: loc }).then((r) => live && setRes(r)).catch(() => undefined), 120);
    return () => { live = false; clearTimeout(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  const fields = new Map((res?.fields ?? []).map((f) => [f.key, f]));
  const kind = wf ? "weather_file" : loc.weather_station_id !== undefined ? "station" : "none";
  const sourceWord = kind === "weather_file" ? "weather file" : "weather station";
  const oldEpw = Object.keys(dc).filter((k) => isOldEpwEntry(dc[k] as Json));

  const setDc = (k: string, v: Json | undefined) => {
    const next = { ...dc };
    if (v === undefined) delete next[k]; else next[k] = v;
    const n = { ...loc };
    if (Object.keys(next).length) n.design_conditions = next; else delete n.design_conditions;
    setLoc(n);
  };
  const pickStation = (v: string | undefined) => {
    const n = { ...loc };
    if (v === undefined) { delete n.weather_station_id; delete n.weather_station_name; }
    else { n.weather_station_id = v; n.weather_station_name = ctx.lib.stations.find((s) => s.id === v)?.name ?? ""; delete n.weather_file; }
    setLoc(n);
  };
  const removeFile = () => { const n = { ...loc }; delete n.weather_file; delete n.weather_station_name; setLoc(n); };
  const dcSchema = resolve(schemaAt(["location", "design_conditions"]));
  const stationSchema = resolve(schemaAt(["location"])).properties!.weather_station_id;

  const row = (k: string) => {
    const f = fields.get(k);
    const schema = dcSchema.properties![k];
    const s = resolve(schema);
    const entered = k in dc;
    const placeholder = f && !entered ? show(f.value, "") : "";
    const input = s.enum
      ? <Select id={`dc-${k}`} value={entered ? String(dc[k]) : undefined} onChange={(v) => setDc(k, v)}
          placeholder={placeholder ? `${placeholder} (${f!.origin === "default" ? "default" : "from " + sourceWord})` : "Choose…"}
          options={s.enum.map((v) => ({ value: String(v), label: String(v) }))} />
      : <QuantityInput id={`dc-${k}`} value={dc[k] as Json | undefined} schema={schema} placeholder={placeholder}
          onChange={(v) => setDc(k, isOldEpwEntry(dc[k] as Json) && v !== undefined && isWrapped(v) ? (v as Obj).value as Json : v)} />;
    let status;
    if (!f) status = <span className="muted">…</span>;
    else if (f.origin === "entered") {
      const same = f.source_value !== null && f.value !== null && (typeof f.value === "string" ? f.value === f.source_value
        : Math.abs(f.value - Number(f.source_value)) <= 0.005 * Math.max(1, Math.abs(f.value)));
      const would = same ? <> · same as {INDOOR.includes(k) ? "the default" : `the ${sourceWord}`}</>
        : f.source_value !== null
        ? <> · replaces {INDOOR.includes(k) ? "the default" : `the ${sourceWord}’s`} {show(f.source_value, f.unit)}</>
        : null;
      status = <><span className="origin entered">Your value</span>{would}
        <button type="button" className="link-btn" onClick={() => setDc(k, undefined)}>
          {f.source_value !== null ? (INDOOR.includes(k) ? "use default" : `use ${sourceWord} value`) : "clear"}</button></>;
    } else if (f.origin === "missing") status = <span className="origin missing">Needed: no weather source gives it</span>;
    else if (f.origin === "default") status = <span className="origin default">RightTon default{f.value !== null ? `: ${show(f.value, f.unit)}` : ""}</span>;
    else status = <span className={`origin ${f.origin}`}>From the {sourceWord}: {show(f.value, f.unit)}</span>;
    return (
      <div className="dc-row" key={k} data-key={k} data-origin={f?.origin ?? ""}>
        <label htmlFor={`dc-${k}`}>{humanize(k)}</label>
        {input}
        <p className="dc-status">{status}</p>
        {more && schema.description && <p className="help">{schema.description}</p>}
      </div>
    );
  };
  const visible = (keys: string[]) => keys.filter((k) => more || BASIC.has(k) || k in dc || fields.get(k)?.origin === "missing");

  return (
    <div className="stack">
      <div className="card">
        <h2>Location</h2>
        <p className="muted">RightTon needs the outdoor design conditions for your area. They come from <strong>one weather source</strong>: a built-in weather station, or an EPW weather file for a closer place. There is no address field.</p>
        <div className={`source-now ${kind}`} role="status">
          {kind === "station" && <>Using weather station <strong>{res?.source.name ?? String(loc.weather_station_name ?? loc.weather_station_id)}</strong>.</>}
          {kind === "weather_file" && <>Using weather file <strong>{String(wf!.city ?? "")}</strong>{wf!.source_file ? <> ({String(wf!.source_file)})</> : null}.
            <button type="button" className="link-btn" onClick={removeFile}>remove</button></>}
          {kind === "none" && <>No weather source. Pick a station or load a weather file, or type the basic outdoor values below yourself.</>}
        </div>
        <div className="fields">
          <Field name="weather_station_id" schema={stationSchema} value={loc.weather_station_id} ctx={ctx} onChange={(v) => pickStation(v as string | undefined)} />
          <div className="field"><label>Or a weather file</label><button className="btn" onClick={pickEpw}>{wf ? "Load a different EPW file…" : "Load an EPW weather file…"}</button>
            <p className="help">Free EPW files for thousands of places are published at climate.onebuilding.org. The file is read in your browser; only its weather summary is kept in the house file.</p></div>
        </div>
        <p className="help">Choosing a station replaces a loaded weather file, and loading a file replaces the station. Values you typed under design conditions are kept either way.</p>
      </div>
      <div className="card">
        <h3>Design conditions</h3>
        <p className="muted">You do not need to type anything here when a weather source is chosen: each grey value is what the calculation uses and where it comes from. <strong>A value you type always wins</strong> over the weather source for that one field, and is kept when you change the source. Clear it to go back.</p>
        {oldEpw.length > 0 && !wf && <p className="warn-box">This file was saved by an older version, which stored the weather file’s values as if you had typed them, so they do not follow your setpoints. Load the EPW file again to fix this; values you typed yourself are kept.</p>}
        {res?.error && kind === "none" && <p className="bad-text small">{res.error}</p>}
        <h4 className="dc-group">Outdoor</h4>
        <div className="dc-rows">{visible(OUTDOOR).map(row)}</div>
        <h4 className="dc-group">Indoor (your choices; no weather source sets these)</h4>
        <div className="dc-rows">{visible(INDOOR).map(row)}</div>
        <p className="help">Humidity difference is worked out from the weather source and your cooling setpoint and indoor humidity, so it follows them. If you type it yourself, it stays fixed.</p>
        <button type="button" className="btn ghost small" onClick={() => setMore(!more)} aria-expanded={more}>{more ? "Show fewer" : "Show all fields and explanations"}</button>
      </div>
    </div>
  );
}
