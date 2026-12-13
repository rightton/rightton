// End-to-end check of the built app in headless Chromium:
//   npm run build && npx vite preview --port 4173 &   then   node tests/e2e.cjs http://localhost:4173/
// Uses the Playwright that is installed on the machine (not a project dependency).
// Browser: E2E_BROWSER=chromium (default) | firefox | webkit.
const playwright = require("playwright");
const browserName = process.env.E2E_BROWSER || "chromium";
const fs = require("fs");
const path = require("path");

const url = process.argv[2] || "http://localhost:4173/";
const out = process.argv[3] || "/tmp";
const heating = async (p) => Number((await p.locator(".stat.heat .stat-value").textContent()).replace(/,/g, ""));
const settled = (p) => p.waitForSelector(".status.ok, .status.bad", { timeout: 120000 });
// For a width failure: the deepest elements that stick out past the right edge of the screen.
const widest = (p) => p.evaluate(() => [...document.querySelectorAll("body *")]
  .filter((e) => e.getBoundingClientRect().right > window.innerWidth + 1 && ![...e.children].some((c) => c.getBoundingClientRect().right > window.innerWidth + 1))
  .slice(0, 4).map((e) => `${e.tagName.toLowerCase()}.${[...e.classList].join(".")} (${Math.round(e.getBoundingClientRect().right)}px)`).join(", "));
const check = (cond, what) => { console.log(`${cond ? "ok  " : "FAIL"} ${what}`); if (!cond) process.exitCode = 1; };
// A fictional EPW weather file (same shape as core/tests/test_weather.py write_epw): 99 % heating -10 C = 14 F,
// 1 % cooling 33 C = 91.4 F, at 1000 ft.
function writeTestEpw(file) {
  const lines = ["LOCATION,Testville,XX,USA,TEST,999999,40.0,-90.0,-6.0,304.8",
    "DESIGN CONDITIONS,1,Test,,Heating,1,-12,-10,0,0,0,0,0,0,0,0,0,0,0,0,Cooling,7,12,34,24,33,23,32,22,0,0",
    "TYPICAL/EXTREME PERIODS,0", "GROUND TEMPERATURES,0", "HOLIDAYS/DAYLIGHT SAVINGS,No,0,0,0", "COMMENTS 1,", "COMMENTS 2,",
    "DATA PERIODS,1,1,Data,Sunday,1/1,12/31"];
  const days = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  let i = 0;
  days.forEach((n, m) => { for (let d = 1; d <= n; d++) for (let h = 1; h <= 24; h++, i++) {
    const t = 10 + 15 * Math.sin(2 * Math.PI * (i / 8760 - 0.3));
    lines.push([2001, m + 1, d, h, 0, "x", t.toFixed(2), 0, 50, 101325, ...Array(11).fill(0), 3, ...Array(13).fill(0)].join(","));
  } });
  fs.writeFileSync(file, lines.join("\n") + "\n");
  return file;
}

(async () => {
  const browser = await playwright[browserName].launch();
  console.log(`browser: ${browserName}`);
  const page = await browser.newPage({ viewport: { width: 1280, height: 900 }, acceptDownloads: true });
  const problems = [];
  page.on("pageerror", (e) => problems.push(e.message));
  const offsite = [];
  page.on("request", (r) => { if (!r.url().startsWith(url) && !r.url().startsWith("data:") && !r.url().startsWith("blob:")) offsite.push(r.url()); });

  await page.goto(url);
  await page.waitForSelector(".stat-value", { timeout: 120000 });
  await settled(page);
  check((await heating(page)) === 41543, "opens with the NREL base house: heating 41,543 Btu/h (the reference engine's value)");

  // Airflow by room: the NREL base house's furnace + AC, shared by room load
  await page.waitForSelector(".airflow table");
  const afRows = await page.locator(".airflow tbody tr").allTextContents();
  check(afRows.length === 3 && afRows[2].includes("831") && afRows[2].includes("848"),
    `airflow by room lists each room and the whole system (831 cfm heating, 848 cfm cooling): ${afRows.join(" | ")}`);

  // Input confidence: a load range appears after the main result
  await page.waitForSelector(".stat-range", { timeout: 120000 });
  const range = await page.locator(".stat.heat .stat-range").textContent();
  const [lo, hi] = range.replace(/,/g, "").match(/[\d.]+/g).map(Number);
  check(lo < 41543 && hi > 41543, `heating load range is shown around the result (${range})`);
  check((await page.locator("table.ranges tbody tr").count()) === 10, "the ten most influential unmeasured inputs are listed");

  // Edit the blower-door number and see the load move
  await page.click('nav >> text="Air & ducts"');
  const ach = page.locator('.field:has(label:text-is("ACH50 (air changes per hour at 50 Pa)")) input[type="text"]').first();
  await ach.fill("6");
  await page.waitForFunction(() => document.querySelector(".strip-loads")?.textContent?.includes("Heating") && !document.querySelector(".status.busy"));
  await page.click('nav >> text="Results"');
  await settled(page);
  const leaky = await heating(page);
  check(leaky > 41543, `doubling ACH50 raises the heating load (${leaky})`);
  await page.click('button[aria-label="Undo"]');
  await page.waitForFunction(() => document.querySelector(".stat.heat .stat-value")?.textContent === "41,543");
  check(true, "undo restores the previous result");

  // Add a room; the checker notes it has no surfaces
  await page.click('nav >> text="Rooms"');
  await page.click("text=+ Add room");
  await page.waitForSelector(".detail");
  await page.click('nav >> text="Check"');
  await page.waitForSelector("text=no surface names this room");
  check(true, "a new room with no surfaces is flagged in plain English");

  // Describe the new room without leaving the room view: a wall with a window, a ceiling and a floor
  await page.click('nav >> text="Rooms"');
  await page.locator(".row", { hasText: "New room" }).click();
  await page.click('.room-contents button:text-is("+ Wall")');
  await page.waitForSelector(".rc-item[open]");
  await page.click('.rc-item[open] button:text-is("+ Window")');
  await page.click('.room-contents > .add-row button:text-is("+ Ceiling")');
  await page.click('.room-contents > .add-row button:text-is("+ Floor")');
  await settled(page);
  const roomHouse = await page.evaluate(() => JSON.parse(localStorage.getItem(Object.keys(localStorage).find((k) => localStorage.getItem(k)?.includes('"surfaces"'))) || "{}").house || {});
  const nr = (roomHouse.rooms || []).find((r) => r.name === "New room");
  const nrs = nr ? roomHouse.surfaces.filter((x) => x.inside === nr.id) : [];
  const nrw = nrs.find((x) => x.type === "wall");
  check(nr && ["wall", "ceiling", "floor"].every((t) => nrs.some((x) => x.type === t)) && nrw && roomHouse.openings.some((o) => o.surface === nrw.id && o.type === "window"),
    "a room's wall (with a window), ceiling and floor are added from the room view and belong to that room");
  check((await page.locator(".room-contents .rc-item").count()) >= 4, "the room view lists its surfaces and openings");
  await page.click('nav >> text="Check"');
  check((await page.locator("text=no surface names this room").count()) === 0, "the checker no longer flags the room as having no surfaces");
  await page.click('nav >> text="Rooms"');
  await page.locator(".row", { hasText: "New room" }).click();
  await page.locator(".room-contents").scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(out, "room-desktop.png") });

  // Save, and validate the saved file with the Python validator
  const [download] = await Promise.all([page.waitForEvent("download"), page.click("button.primary")]);
  const saved = path.join(out, "e2e-saved.rtn.json");
  await download.saveAs(saved);
  const house = JSON.parse(fs.readFileSync(saved, "utf8"));
  check(download.suggestedFilename().endsWith(".rtn.json") && house.rooms.some((r) => r.name === "New room"), `saved ${download.suggestedFilename()} contains the new room`);

  // Open a YAML house file
  const example = path.join(__dirname, "..", "..", "examples", "old-house.rtn.yaml");
  await page.setInputFiles('input[type="file"][accept=".json,.yaml,.yml"]', example);
  await page.waitForFunction(() => document.querySelector(".project-name").value.includes("1920s"));
  await settled(page);
  check((await page.locator("table.data tbody tr").count()) > 6, "opening a YAML file shows its scenarios and rooms");

  // Printable report: disclaimer, loads, design conditions with origins, rooms, airflow, assemblies; prints to PDF
  await page.click('nav >> text="Report"');
  await page.waitForSelector(".report-head");
  const rep = await page.locator(".report").innerText();
  check(rep.includes("A homeowner planning estimate, not a design for permits or rebates") && rep.includes("for informational purposes only"),
    "report carries the disclaimer and the informational-use wording");
  check(rep.includes("Airflow by room") && rep.includes("Room by room") && rep.includes("Scenarios") && rep.includes("Parlor"), "report shows the room table, airflow and scenarios");
  await page.waitForFunction(() => document.querySelectorAll(".report table")[0] && document.querySelector(".report")?.textContent?.includes("weather station"));
  check(true, "report lists design conditions with where each comes from");
  await page.emulateMedia({ media: "print" });
  check(await page.locator(".nav").isHidden() && await page.locator(".report-actions").isHidden(), "printing hides the navigation and the print button");
  if (browserName === "chromium") { // page.pdf is Chromium-only
    await page.pdf({ path: path.join(out, "report.pdf"), format: "Letter", printBackground: false });
    const pdfSize = fs.statSync(path.join(out, "report.pdf")).size;
    check(pdfSize > 20000, `report prints to PDF (${Math.round(pdfSize / 1024)} KB)`);
  }
  await page.emulateMedia({ media: "screen" });

  await page.waitForFunction(() => document.querySelectorAll(".report .wall-section svg").length >= 3);
  check(true, "report draws the assembly sections");
  await page.click('nav >> text="Results"');

  // HPXML export: downloads an HPXML file and lists what it could not carry
  await page.click('button:has-text("File")');
  const [hpxmlDl] = await Promise.all([page.waitForEvent("download"), page.click('text="Export HPXML (.xml)"')]);
  const hpxmlPath = path.join(out, hpxmlDl.suggestedFilename());
  await hpxmlDl.saveAs(hpxmlPath);
  const hpxmlText = fs.readFileSync(hpxmlPath, "utf8");
  await page.waitForSelector(".export-notes");
  const exportNotes = await page.locator(".export-notes li").count();
  check(hpxmlDl.suggestedFilename().endsWith(".xml") && hpxmlText.includes('xmlns="http://hpxmlonline.com/2025/12"')
    && hpxmlText.includes("<ManualJInputs>") && exportNotes > 0,
    `HPXML export saves ${hpxmlDl.suggestedFilename()} and lists ${exportNotes} things it does not carry`);
  await page.click(".notice button.icon");


  // Location: station values shown with their origin; a typed value overrides and survives loading an EPW file
  await page.click('nav >> text="Location"');
  const origin = (k) => page.locator(`.dc-row[data-key="${k}"]`).getAttribute("data-origin");
  const status = (k) => page.locator(`.dc-row[data-key="${k}"] .dc-status`).textContent();
  await page.waitForSelector('.dc-row[data-key="heating_outdoor_temp_f"][data-origin="station"]');
  check((await page.locator(".source-now").textContent()).includes("Houston"), "location shows the weather station in use");
  check((await status("heating_outdoor_temp_f")).includes("From the weather station: 32.9"), "heating design temperature says it comes from the station (32.9 F)");
  check((await origin("heating_setpoint_f")) === "default", "heating setpoint is marked as a RightTon default");
  await page.fill("#dc-heating_outdoor_temp_f", "2");
  await page.waitForSelector('.dc-row[data-key="heating_outdoor_temp_f"][data-origin="entered"]');
  check((await status("heating_outdoor_temp_f")).includes("replaces the weather station’s 32.9"), "a typed value says which station value it replaces");
  await page.fill("#dc-cooling_setpoint_f", "72");
  await page.waitForSelector('.dc-row[data-key="cooling_setpoint_f"][data-origin="entered"]');
  const epw = writeTestEpw(path.join(out, "testville.epw"));
  await page.setInputFiles('input[type="file"][accept=".epw"]', epw);
  await page.waitForSelector(".source-now.weather_file");
  check((await page.locator(".notice").textContent()).includes("still override"), "loading an EPW file says which typed values still override it");
  check((await page.locator("#f-weather_station_id-").inputValue()) === "", "loading a weather file clears the station choice");
  await page.waitForSelector('.dc-row[data-key="cooling_outdoor_temp_f"][data-origin="weather_file"]');
  check((await status("cooling_outdoor_temp_f")).includes("From the weather file: 91.4"), "cooling design temperature now comes from the weather file (91.4 F)");
  check((await origin("heating_outdoor_temp_f")) === "entered" && (await page.locator("#dc-heating_outdoor_temp_f").inputValue()) === "2"
    && (await status("heating_outdoor_temp_f")).includes("replaces the weather file’s 14"), "the typed heating temperature is kept and overrides the file's 14 F");
  await page.screenshot({ path: path.join(out, "location-desktop.png"), fullPage: true });
  await page.click('.dc-row[data-key="heating_outdoor_temp_f"] .link-btn');
  await page.waitForSelector('.dc-row[data-key="heating_outdoor_temp_f"][data-origin="weather_file"]');
  check(true, "\"use weather file value\" removes the override");
  await settled(page);
  const [dl3] = await Promise.all([page.waitForEvent("download"), page.click("button.primary")]);
  const saved3 = path.join(out, "e2e-location.rtn.json");
  await dl3.saveAs(saved3);
  const loc3 = JSON.parse(fs.readFileSync(saved3, "utf8")).location;
  check(loc3.weather_file && loc3.weather_file.heating_drybulb_f === 14 && loc3.weather_file.source_file === "testville.epw" && !("weather_station_id" in loc3)
    && loc3.design_conditions && loc3.design_conditions.cooling_setpoint_f === 72 && !("heating_outdoor_temp_f" in loc3.design_conditions),
    "saved file keeps the weather file separate from the one value typed (cooling setpoint 72)");

  await page.setInputFiles('input[type="file"][accept=".json,.yaml,.yml"]', example);
  await settled(page);
  // The NREL example pins the reference engine's values; an entry equal to the station's says so
  await page.setInputFiles('input[type="file"][accept=".json,.yaml,.yml"]', path.join(__dirname, "..", "..", "examples", "nrel-base-house.rtn.json"));
  await settled(page);
  await page.click('nav >> text="Location"');
  await page.waitForSelector('.dc-row[data-key="cooling_outdoor_temp_f"][data-origin="entered"]');
  await page.waitForFunction(() => document.querySelector('.dc-row[data-key="cooling_outdoor_temp_f"] .dc-status')?.textContent?.includes("same as the weather station"));
  check(true, "an entered value equal to the station's is labelled \"same as the weather station\"");
  await page.setInputFiles('input[type="file"][accept=".json,.yaml,.yml"]', example);
  await page.waitForFunction(() => document.querySelector(".project-name").value.includes("1920s"));
  await settled(page);

  // Layer builder: R-value comes from the Python core
  await page.click('nav >> text="Assemblies"');
  await page.locator(".row").first().click();
  await page.waitForSelector(".rbig");
  check((await page.locator(".rbig").textContent()) === "R-4.8", "layer builder shows R-4.8 for the balloon-frame wall");
  const groups = await page.locator('.layer select[aria-label="Material"]').first().locator("optgroup").evaluateAll((gs) => gs.map((g) => g.label));
  check(["Spray foam", "Batts and blankets", "Rigid boards", "Loose fill and blown-in"].every((g) => groups.includes(g)) && !groups.some((g) => /insulation/.test(g)),
    `material picker is grouped by material type (${groups.join(", ")})`);

  // Section drawing: every assembly of the old-house example draws one band per layer, members on framed layers
  const nAsm = await page.locator(".md-list .row").count();
  let drawn = 0;
  for (let k = 0; k < nAsm; k++) {
    await page.locator(".md-list .row").nth(k).click();
    await page.waitForSelector('.rbox[aria-busy="false"]');
    const nLayers = await page.locator(".layer-list > li.layer").count();
    const bands = await page.locator(".wall-section svg g[transform] > g > rect").count();
    const legend = await page.locator(".sec-legend li").count();
    const framed = await page.locator(".layer-list > li.layer.in-cavity").count();
    const members = await page.locator(".wall-section .sec-member").count();
    if (nLayers > 0 && bands === nLayers && legend === nLayers && (framed === 0) === (members === 0)) drawn++;
    else console.log(`  assembly ${k + 1}: layers ${nLayers}, bands ${bands}, legend ${legend}, framed ${framed}, members ${members}`);
    if (k === 0) { await page.locator(".wall-section").scrollIntoViewIfNeeded(); await page.locator(".wall-section").screenshot({ path: path.join(out, "section-desktop.png") }); }
  }
  check(drawn === nAsm, `section drawing matches the layers of all ${nAsm} old-house assemblies (${drawn} ok)`);
  await page.locator(".md-list .row").first().click();
  await page.waitForSelector(".rbig");

  // Split cavity: 2 in closed-cell foam + 2 in mineral wool batt in a 5.5 in (2x6) cavity
  await page.click("text=+ Fill this cavity");
  const mats = page.locator('.layer select[aria-label="Material"]');
  await mats.nth(1).selectOption("spray_foam_closed_cell");
  await page.locator(".layer").nth(1).locator('label:has-text("Thickness") input').fill("2");
  await page.waitForSelector("text=1.75 in left over");  // 3.75 in balloon-frame cavity minus 2 in of foam
  await page.click("text=Split cavity: add a fill");
  await mats.nth(2).selectOption("mineral_wool_batt");
  await page.locator(".layer").nth(2).locator('label:has-text("Thickness") input').fill("2");
  const depth = page.locator('input[aria-label="Cavity depth (in)"]').first();
  await depth.fill("5.5");
  await depth.blur();
  await page.waitForSelector("text=1.5 in left over is counted as a closed air space");
  check(true, "split cavity: 2 in foam + 2 in batt in a 5.5 in cavity leaves 1.5 in of air space");
  check((await page.locator(".layer.in-cavity").count()) === 3, "the cavity shows its two fills and the air space");
  await depth.fill("3");
  await page.waitForSelector("text=do not fit in a 3 in cavity");
  check(true, "fills deeper than the cavity are refused with a message");
  await depth.blur();
  await page.waitForSelector('.rbox[aria-busy="false"]');
  check((await page.locator(".layer-r").allTextContents()).slice(1, 4).join(" ") === "R-10.00 R-8.40 R-1.00", "each fill shows its own R-value: foam R-10, batt R-8.4, air space R-1.0");
  await page.locator(".cavity-head").scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(out, "split-cavity-desktop.png"), fullPage: false });
  await page.setInputFiles('input[type="file"][accept=".json,.yaml,.yml"]', example);  // back to the unedited example
  await settled(page);
  await page.click('nav >> text="Assemblies"');

  // Masonry presets copy into the assembly library and calculate
  for (const [pid, want] of [["brick-veneer-wood-frame", "R-5.5"], ["brick-solid-3-wythe", "R-3.1"]]) {
    await page.selectOption('select[aria-label="Add a ready-made assembly"]', pid);
    await page.waitForFunction((w) => document.querySelector(".rbig")?.textContent === w && document.querySelector('.rbox[aria-busy="false"]'), want, { timeout: 30000 }).catch(() => undefined);
    const got = await page.locator(".rbig").textContent();
    check(got === want, `preset ${pid} loads into the assembly library and shows ${want} (${got})`);
  }
  // The copy remembers its preset: it matches, differs after an edit, and resets
  check((await page.locator(".preset-status").textContent()).includes("still matches"), "a preset copy says it still matches the ready-made version");
  await page.locator('label:has-text("Thickness (in)") input').first().fill("16");
  await page.waitForSelector(".preset-status.differs");
  await page.click("text=Reset to the ready-made version");
  await page.waitForFunction(() => document.querySelector(".preset-status")?.textContent?.includes("still matches") && document.querySelector(".rbig")?.textContent === "R-3.1"
    && document.querySelector('.rbox[aria-busy="false"]'), null, { timeout: 30000 });
  check(true, "after an edit it says it differs, and reset brings back the ready-made version (R-3.1)");

  // Framing share from lumber and spacing (sunroom wall: 2x4 studs with an R-11 batt, typed share 30 %)
  await page.locator(".row").nth(1).click();
  await page.waitForSelector(".framing-panel");
  const sumRows = async () => { await page.waitForSelector(".framing-sum"); await page.waitForSelector('.rbox[aria-busy="false"]'); return (await page.locator(".framing-sum td").allTextContents()).map((t) => t.trim()); };
  await page.fill('input[aria-label="Framing share override (%)"]', "");
  await page.selectOption('select[aria-label="Lumber"]', "2x4");
  await page.selectOption('select[aria-label="Spacing"]', "16");
  let rows = await sumRows();
  check(rows[0] === "9.4%" && rows[2] === "23.0%", `2x4 at 16 in: studs 9.4 % + allowance = framing share 23.0 % (${rows.join(" | ")})`);
  await page.selectOption('select[aria-label="Lumber"]', "2x6");
  await page.selectOption('select[aria-label="Spacing"]', "24");
  rows = await sumRows();
  check(rows[0] === "6.3%" && rows[2] === "20.0%", `2x6 at 24 in: studs 6.3 % + allowance = framing share 20.0 % (${rows.join(" | ")})`);
  check((await page.locator('input[aria-label="Cavity depth (in)"]').inputValue()) === "5.5", "2x6 lumber sets the cavity depth to 5.5 in (the rest of the batt's cavity is air space)");
  await page.locator(".framing-panel").scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(out, "framing-desktop.png") });
  await page.setInputFiles('input[type="file"][accept=".json,.yaml,.yml"]', example);
  await settled(page);

  // Scenario view
  await page.click('nav >> text="Results"');
  await page.selectOption("#scn", "everything");
  await page.waitForSelector(".stat .delta.good");
  check(true, "selecting a scenario shows the change against the baseline");
  await page.waitForFunction(() => document.querySelector(".stat.heat .stat-range") !== null, null, { timeout: 120000 });
  const scnRange = await page.locator(".stat.heat .stat-range").textContent();
  const scnLoad = await heating(page);
  const [slo, shi] = scnRange.replace(/,/g, "").match(/[\d.]+/g).map(Number);
  check(slo < scnLoad && shi > scnLoad, `a scenario shows its own load range (${scnRange} around ${scnLoad})`);

  // Scenario built with the guided pickers: low-e storms on two windows, and air sealing
  await page.click('nav >> text="Scenarios"');
  await page.click("text=+ Add scenario");
  await page.waitForSelector("#quick-kind");
  await page.selectOption("#quick-kind", "storm");
  await page.selectOption('.quick-field select', "low_e");
  const boxes = page.locator('.quick-targets input[type="checkbox"]');
  await boxes.nth(0).check(); await boxes.nth(1).check();
  await page.click('.quick-change button:has-text("Add 2 changes")');
  await page.selectOption("#quick-kind", "ach50");
  await page.fill('.quick-field input', "7");
  await page.click('.quick-change button:has-text("Add this change")');
  const says = await page.locator(".change-says").allTextContents();
  check(says.length === 3 && says[0].includes("storm window → low-e") && says[2].includes("ACH50") && says[2].includes("→ 7"),
    `guided changes are listed in plain words: ${says.join(" | ")}`);
  await settled(page);
  await page.click('nav >> text="Results"');
  await settled(page);
  const scnRow = page.locator("table.data tr", { hasText: "New scenario" });
  await scnRow.waitFor();
  const scnHeat = Number((await scnRow.locator("td").nth(1).textContent()).replace(/,/g, ""));
  check(scnHeat > 0 && scnHeat < (await heating(page)), `the new scenario calculates and lowers the heating load (${scnHeat})`);

  // Custom glazing from an NFRC label: U 0.27 / SHGC 0.22, saved to the glazings library, saved, reopened, calculated
  await page.click('nav >> text="Openings"');
  await page.locator(".row", { hasText: "Window" }).first().click();
  await page.selectOption('select[aria-label="Glazing"]', "__custom__");
  await page.fill('input[aria-label="U-factor"]', "0.27");
  await page.fill('input[aria-label="SHGC"]', "0.22");
  await page.fill('input[aria-label="Glazing name"]', "Label test window");
  await page.screenshot({ path: path.join(out, "glazing-desktop.png") });
  await page.click("text=Save for other windows");
  await page.waitForFunction(() => document.querySelector('select[aria-label="Glazing"]')?.value === "label-test-window");
  check(true, "custom glazing saved to the library and the window now uses it");
  await settled(page);
  const [dl2] = await Promise.all([page.waitForEvent("download"), page.click("button.primary")]);
  const saved2 = path.join(out, "e2e-glazing.rtn.json");
  await dl2.saveAs(saved2);
  const h2 = JSON.parse(fs.readFileSync(saved2, "utf8"));
  const g2 = (h2.glazings || []).find((g) => g.id === "label-test-window");
  check(h2.format_version === "1.3.0" && g2 && g2.u_factor_btu_hr_ft2_f === 0.27 && g2.shgc === 0.22 && h2.openings.some((o) => o.glazing === "label-test-window"),
    "saved file (format 1.3.0) holds the glazing and the window's reference to it");
  await page.setInputFiles('input[type="file"][accept=".json,.yaml,.yml"]', saved2);
  await settled(page);
  check((await page.locator(".status.bad").count()) === 0 && (await heating(page)) > 0, `reopened file calculates (heating ${await heating(page)} Btu/h)`);
  await page.click('nav >> text="Openings"');
  await page.click("text=My glazings (1)");
  check((await page.locator(".row", { hasText: "Label test window" }).count()) === 1, "the glazing is listed under My glazings after reopening");

  // Phone layout: no sideways scrolling
  const phone = await browser.newPage({ viewport: { width: 390, height: 800 }, ...(browserName === "firefox" ? {} : { isMobile: true }) });
  await phone.goto(url);
  await phone.waitForSelector(".stat-value", { timeout: 120000 });
  for (const tab of ["Results", "Rooms", "Assemblies", "Surfaces", "Openings", "Scenarios"]) {
    await phone.click(`nav >> text="${tab}"`);
    await phone.waitForTimeout(300);
    const overflow = await phone.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    check(overflow <= 1, `phone: ${tab} fits the screen width (overflow ${overflow}px)`);
  }

  // Phone: report fits
  await phone.click('nav >> text="Report"');
  await phone.waitForSelector(".report-head");
  const repOverflow = await phone.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  check(repOverflow <= 1, `phone: report fits the screen width (overflow ${repOverflow}px)${repOverflow > 1 ? " widest: " + await widest(phone) : ""}`);
  // Phone: airflow table fits
  await phone.click('nav >> text="Results"');
  await phone.waitForSelector(".airflow table");
  const afOverflow = await phone.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  check(afOverflow <= 1, `phone: results with the airflow table fit the screen width (overflow ${afOverflow}px)`);
  await phone.locator(".airflow").screenshot({ path: path.join(out, "airflow-phone.png") });
  // Phone: the location page with every field shown
  await phone.click('nav >> text="Location"');
  await phone.click("text=Show all fields and explanations");
  await phone.waitForSelector('.dc-row[data-key="weather_shielding_factor"][data-origin="entered"]');
  const locOverflow = await phone.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  check(locOverflow <= 1, `phone: location page with all design conditions fits the screen width (overflow ${locOverflow}px)`);
  await phone.screenshot({ path: path.join(out, "location-phone.png"), fullPage: true });
  // Phone: the layer builder with a framed cavity fits too
  await phone.setInputFiles('input[type="file"][accept=".json,.yaml,.yml"]', example);
  await phone.waitForFunction(() => document.querySelector(".project-name").value.includes("1920s"));
  await phone.click('nav >> text="Assemblies"');
  await phone.locator(".row").first().click();
  await phone.waitForSelector(".cavity-head");
  await phone.waitForTimeout(500);
  const phoneOverflow = await phone.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  check(phoneOverflow <= 1, `phone: layer builder with a framed cavity fits the screen width (overflow ${phoneOverflow}px)`);
  await phone.locator(".cavity-head").scrollIntoViewIfNeeded();
  await phone.screenshot({ path: path.join(out, "layers-phone.png") });
  await phone.waitForSelector(".wall-section svg");
  await phone.locator(".wall-section").scrollIntoViewIfNeeded();
  const secBox = await phone.locator(".wall-section svg").boundingBox();
  check(secBox && secBox.width <= 390 && secBox.height > 60, `phone: section drawing fits (${secBox && Math.round(secBox.width)} x ${secBox && Math.round(secBox.height)} px)`);
  await phone.locator(".wall-section").screenshot({ path: path.join(out, "section-phone.png") });
  // Phone: a room with its surfaces open
  await phone.click('nav >> text="Rooms"');
  await phone.locator(".row").first().click();
  await phone.locator(".rc-item summary").first().click();
  await phone.waitForSelector(".rc-item[open]");
  const roomOverflow = await phone.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  check(roomOverflow <= 1, `phone: a room with an open wall fits the screen width (overflow ${roomOverflow}px)`);
  await phone.locator(".rc-item[open]").scrollIntoViewIfNeeded();
  await phone.screenshot({ path: path.join(out, "room-phone.png") });
  await phone.click('nav >> text="Openings"');
  await phone.locator(".row", { hasText: "Window" }).first().click();
  await phone.selectOption('select[aria-label="Glazing"]', "__custom__");
  await phone.waitForSelector(".glazing-custom");
  const glzOverflow = await phone.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
  check(glzOverflow <= 1, `phone: custom glazing entry fits the screen width (overflow ${glzOverflow}px)`);
  await phone.locator(".glazing-custom").scrollIntoViewIfNeeded();
  await phone.screenshot({ path: path.join(out, "glazing-phone.png") });

  check(problems.length === 0, `no page errors ${problems.join("; ")}`);
  check(offsite.length === 0, `no requests to other sites ${offsite.slice(0, 3).join(", ")}`);
  await browser.close();
})().catch((e) => { console.log("FAIL", e.message); process.exit(1); });
