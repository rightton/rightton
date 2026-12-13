// Editor for one scenario's list of changes (set / add / remove against the baseline).
// Guided pickers write ordinary change rows; the raw rows stay editable for anything else.
import { useState } from "react";
import { humanize, pretty } from "../schemaUtil";
import { list } from "../state";
import type { House, Json, Library, Obj } from "../types";
import { refOptions, type Ctx } from "./Field";

function leafPaths(house: House): string[] {
  const out: string[] = [];
  const walk = (node: Json, path: string, depth: number) => {
    if (out.length > 1500 || depth > 6) return;
    if (Array.isArray(node)) {
      node.forEach((v, i) => { if (v && typeof v === "object" && !Array.isArray(v)) walk(v, `${path}/${typeof v.id === "string" ? v.id : i}`, depth + 1); });
    } else if (node && typeof node === "object") {
      if ("value" in node && Object.keys(node).every((k) => ["value", "source", "confidence"].includes(k))) { out.push(path); return; }
      for (const [k, v] of Object.entries(node)) { if (k === "id" || k === "outline_ft") continue; walk(v, path ? `${path}/${k}` : k, depth + 1); }
    } else if (path) out.push(path);
  };
  for (const key of ["assemblies", "rooms", "spaces", "surfaces", "openings", "air", "hvac", "equipment", "zones", "location"]) if (house[key] !== undefined) walk(house[key], key, 0);
  return out;
}

const show = (v: Json | undefined) => (v === undefined ? "" : typeof v === "string" ? v : JSON.stringify(v));
const parse = (text: string): Json => { try { return JSON.parse(text); } catch { return text; } };

const nameIn = (house: House, section: string, id: string) => {
  const item = list(house, section.split("/")).find((o) => o.id === id);
  return item?.name ? String(item.name) : humanize(id.replace(/-/g, "_"));
};
const lowerFirst = (t: string) => (/^[A-Z]{2}/.test(t) ? t : t.charAt(0).toLowerCase() + t.slice(1));
const WORDS: Record<string, string> = { low_e: "low-e", clear: "clear glass", none: "none" };
const valueText = (v: Json | undefined): string =>
  v && typeof v === "object" && !Array.isArray(v) && "value" in v ? valueText(v.value as Json)
    : typeof v === "string" ? WORDS[v] ?? v : JSON.stringify(v);

/** One change in plain words, or "" when there is nothing better than the path. */
export function describe(c: Obj, house: House): string {
  if (c.op === "add") return `Add to ${String(c.section ?? "").replace(/\//g, " › ")}: ${String((c.item as Obj | undefined)?.name ?? (c.item as Obj | undefined)?.id ?? "new item")}`;
  const parts = String(c.path ?? "").split("/");
  if (parts.length < 2 || !parts[0]) return "";
  const [section, id, ...rest] = parts;
  const field = (k: string) => (/^\d+$/.test(k) ? `layer ${Number(k) + 1}` : lowerFirst(humanize(k)));
  const target = section === "air" ? `Air ${pretty(id)}` : nameIn(house, section, id);
  if (c.op === "remove") return `Remove ${rest.length ? `${rest.map(field).join(", ")} of ` : ""}${target}`;
  return `${target}${rest.length ? `: ${rest.map(field).join(", ")}` : ""} → ${valueText(c.value as Json)}`;
}

type Quick = "" | "ach50" | "assembly" | "glazing" | "storm";

function QuickChange({ house, lib, add }: { house: House; lib: Library; add: (changes: Obj[]) => void }) {
  const [kind, setKind] = useState<Quick>("");
  const [ids, setIds] = useState<string[]>([]);
  const [value, setValue] = useState("");
  const ctx: Ctx = { house, lib, rename: () => undefined };
  const surfaces = list(house, ["surfaces"]).filter((s) => s.assembly !== undefined);
  const windows = list(house, ["openings"]).filter((o) => o.type === "window" || o.type === "skylight");
  const inf = (house.air as Obj | undefined)?.infiltration as Obj | undefined;
  const achKey = inf && "air_changes_per_hr_at_50pa" in inf ? "air_changes_per_hr_at_50pa" : inf && "airflow_cfm_at_50pa" in inf ? "airflow_cfm_at_50pa" : null;
  const reset = (k: Quick) => { setKind(k); setIds([]); setValue(""); };
  const items = kind === "assembly" ? surfaces : kind === "glazing" || kind === "storm" ? windows : [];
  const targets = kind === "assembly" && value
    ? surfaces.filter((s) => { const a = list(house, ["assemblies"]).find((x) => x.id === value); return !a || !a.type || String(s.type).replace("rim_joist", "wall") === a.type; })
    : items;
  const options = kind === "assembly" ? list(house, ["assemblies"]).map((a) => ({ value: a.id as string, label: `${(a.name as string) || a.id}${a.type ? ` (${a.type})` : ""}` }))
    : kind === "glazing" ? refOptions("glazing", ctx) ?? []
    : kind === "storm" ? [{ value: "clear", label: "Clear glass storm" }, { value: "low_e", label: "Low-e storm" }, { value: "none", label: "No storm window" }] : [];
  const ready = kind === "ach50" ? value.trim() !== "" && !Number.isNaN(Number(value)) : value !== "" && ids.length > 0;
  const apply = () => {
    if (kind === "ach50" && achKey) add([{ op: "set", path: `air/infiltration/${achKey}`, value: { value: Number(value), source: "target after air sealing", confidence: "estimated" } }]);
    else {
      const field = kind === "assembly" ? "assembly" : kind === "glazing" ? "glazing" : "storm_window";
      add(ids.map((id) => ({ op: "set", path: `${kind === "assembly" ? "surfaces" : "openings"}/${id}/${field}`, value })));
    }
    reset("");
  };
  return (
    <div className="quick-change">
      <label htmlFor="quick-kind">Add a common change</label>
      <select id="quick-kind" value={kind} onChange={(e) => reset(e.target.value as Quick)}>
        <option value="">Choose…</option>
        {achKey && <option value="ach50">Air sealing: a new blower-door number</option>}
        {surfaces.length > 0 && <option value="assembly">Replace the assembly of some walls, roofs, ceilings or floors</option>}
        {windows.length > 0 && <option value="glazing">Replace windows (new glazing)</option>}
        {windows.length > 0 && <option value="storm">Add storm windows</option>}
      </select>
      {kind === "ach50" && <label className="quick-field">New {achKey === "airflow_cfm_at_50pa" ? "airflow at 50 Pa (cfm)" : "ACH50"}
        <input type="text" inputMode="decimal" value={value} onChange={(e) => setValue(e.target.value)} placeholder={`now ${valueText(inf?.[achKey!] as Json)}`} /></label>}
      {kind !== "" && kind !== "ach50" && <>
        <label className="quick-field">{kind === "assembly" ? "New assembly" : kind === "glazing" ? "New glazing" : "Storm window"}
          <select value={value} onChange={(e) => { setValue(e.target.value); setIds([]); }}>
            <option value="">Choose…</option>
            {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select></label>
        {value && <div className="quick-targets" role="group" aria-label="Apply to">
          <span className="muted small">Apply to</span>
          {targets.map((t) => (
            <label key={t.id as string} className="check"><input type="checkbox" checked={ids.includes(t.id as string)}
              onChange={(e) => setIds(e.target.checked ? [...ids, t.id as string] : ids.filter((x) => x !== t.id))} /> {(t.name as string) || humanize(String(t.id).replace(/-/g, "_"))}</label>
          ))}
          {targets.length > 1 && <button type="button" className="link-btn" onClick={() => setIds(ids.length === targets.length ? [] : targets.map((t) => t.id as string))}>{ids.length === targets.length ? "none" : "all"}</button>}
        </div>}
      </>}
      {kind !== "" && <button type="button" className="btn small primary" disabled={!ready} onClick={apply}>Add {kind === "ach50" ? "this change" : `${ids.length || ""} change${ids.length === 1 ? "" : "s"}`}</button>}
    </div>
  );
}

export function ScenarioEditor({ scenario, setScenario, house, lib }: { scenario: Obj; setScenario: (s: Obj) => void; house: House; lib: Library }) {
  const changes = (Array.isArray(scenario.changes) ? scenario.changes : []) as Obj[];
  const write = (next: Obj[]) => setScenario({ ...scenario, changes: next as Json });
  const set = (i: number, c: Obj) => write(changes.map((x, j) => (j === i ? c : x)));
  const paths = leafPaths(house);
  const sections = ["openings", "surfaces", "assemblies", "rooms", "spaces", "equipment", "air/ventilation", "air/ducts", "hvac/systems",
    ...list(house, ["assemblies"]).map((a) => `assemblies/${a.id}/layers`)];
  const ach = paths.find((p) => p.startsWith("air/infiltration/air_changes") || p.startsWith("air/infiltration/airflow_cfm"));
  return (
    <div className="changes">
      <h4>Changes against the baseline</h4>
      <QuickChange house={house} lib={lib} add={(more) => write([...changes, ...more])} />
      <p className="help">Each change below is written as a path. A path is section/id/field, for example <span className="mono">surfaces/north-wall/assembly</span> or <span className="mono">air/infiltration/air_changes_per_hr_at_50pa</span>. Start typing to pick from this house’s fields. Values may be a number, text, or JSON.</p>
      <datalist id="paths">{paths.map((p) => <option key={p} value={p} />)}</datalist>
      <datalist id="sections">{sections.map((p) => <option key={p} value={p} />)}</datalist>
      <ol className="change-list">
        {changes.map((c, i) => (
          <li key={i} className="change">
            {describe(c, house) && <p className="change-says">{describe(c, house)}</p>}
            <select aria-label="Kind of change" value={(c.op as string) ?? "set"} onChange={(e) => set(i, e.target.value === "add" ? { op: "add", section: "openings", item: {} } : e.target.value === "remove" ? { op: "remove", path: (c.path as string) ?? "" } : { op: "set", path: (c.path as string) ?? "", value: "" })}>
              <option value="set">Set</option><option value="add">Add</option><option value="remove">Remove</option>
            </select>
            {c.op === "add" ? (
              <>
                <input aria-label="Section" list="sections" className="mono" placeholder="section, e.g. openings" value={(c.section as string) ?? ""} onChange={(e) => set(i, { ...c, section: e.target.value })} />
                <textarea aria-label="New item as JSON" className="mono" rows={3} placeholder='{"id": "new-window", "type": "window", …}' defaultValue={JSON.stringify(c.item ?? {}, null, 1)}
                  onBlur={(e) => { const v = parse(e.target.value); if (v && typeof v === "object" && !Array.isArray(v)) set(i, { ...c, item: v }); }} />
              </>
            ) : (
              <>
                <input aria-label="Path" list="paths" className="mono" placeholder="section/id/field" value={(c.path as string) ?? ""} onChange={(e) => set(i, { ...c, path: e.target.value })} />
                {c.op !== "remove" && <input aria-label="New value" className="mono" placeholder="new value" defaultValue={show(c.value)} key={`${i}-${show(c.value)}`}
                  onBlur={(e) => set(i, { ...c, value: parse(e.target.value) })} />}
              </>
            )}
            <button className="icon danger" aria-label="Remove this change" onClick={() => write(changes.filter((_, j) => j !== i))}>×</button>
          </li>
        ))}
      </ol>
      <div className="add-row">
        <button className="btn small" onClick={() => write([...changes, { op: "set", path: "", value: "" }])}>+ Change a value</button>
        {ach && <button className="btn small" onClick={() => write([...changes, { op: "set", path: ach, value: "" }])}>+ Air sealing (new blower-door number)</button>}
        <button className="btn small" onClick={() => write([...changes, { op: "add", section: "openings", item: {} }])}>+ Add an item</button>
        <button className="btn small" onClick={() => write([...changes, { op: "remove", path: "" }])}>+ Remove an item</button>
      </div>
    </div>
  );
}
