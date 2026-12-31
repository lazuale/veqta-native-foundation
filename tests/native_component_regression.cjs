// Direct regression of current assets; historic comparative evidence is retained separately.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");
const base = path.resolve(__dirname, "../static/veqta");
const libs = [
  "vendor/bootstrap/5.3.9/bootstrap.bundle.min.js",
  "vendor/htmx/4.0.2/htmx.min.js",
  "vendor/tom-select/2.7.0/tom-select.complete.min.js",
  "ui.js",
  "card-criteria.js",
];
const form = `<form>
  <select name=direction data-card-codes='{"1":"timesheet_operations","2":"incidents","3":"admission_suspension","4":"personnel_operations"}'>
  <option value="">--</option>
  <option value=1 selected>Time</option>
  <option value=2>Incident</option>
  <option value=3>Admission</option>
  <option value=4>Personnel</option>
  </select>
  <select name=operation_kind>
  <option value="">
  </option>
  </select>
  <select name=organizations>
  <option value=1>Org</option>
  </select>
  <select name=departments>
  <option value=2>Dep</option>
  </select>
  <select name=card_subjects multiple>
  <option value=ts_hours selected>Hours</option>
  </select>
  <input name=period_start type=date>
  <input name=period_end type=date>
  <input type=hidden id=id_card_employees name=card_employees data-card-address=employees data-card-document=0 data-card-search-url="/fixture/options/" data-card-forbidden='["admission_suspension","incidents"]' data-card-labels='{"101":"Employee"}' value='[{"object_id":101,"subjects":[],"organization_at_id":1,"department_at_id":2}]'>
  <input type=hidden id=id_card_equipment name=card_equipment data-card-address=equipment data-card-document=0 data-card-search-url="/fixture/options/" data-card-forbidden='["admission_suspension","incidents"]' value='[]'>
  <button type=button data-apply-common>Apply</button>
  <div data-card-objects>
  </div>
  </form>`;
const fragment = `<section id="target"><select id="swapped" data-searchable-select=always><option value=a selected>A</option><option value=b>B</option></select></section>`;

module.exports = async function nativeComponentRegression(browser, evidence) {
  const server = http.createServer((req, res) => {
    const url = new URL(req.url, "http://localhost");
    if (url.pathname === "/fragment") {
      res.setHeader("content-type", "text/html");
      return res.end(fragment);
    }
    const script = url.pathname.slice(1);
    if (libs.includes(script)) {
      res.setHeader("content-type", "application/javascript");
      return res.end(fs.readFileSync(path.join(base, script)));
    }
    const fixture = url.pathname === "/lifecycle"
      ? '<button id="go" hx-get="/fragment" hx-target="#target" hx-swap="outerHTML">Swap</button>' + fragment
      : form;
    res.setHeader("content-type", "text/html");
    res.end("<!doctype html><meta charset=utf-8>" + fixture +
      libs.map(file => '<script src="/' + file + '"></script>').join(""));
  });
  await new Promise(resolve => server.listen(0, "127.0.0.1", resolve));
  const root = "http://127.0.0.1:" + server.address().port;
  const page = await browser.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  const results = {};
  try {
    await page.goto(root + "/");
    await page.locator("[data-address-panel=employees] details > summary").first().click();
    await page.locator("[data-address-history] summary").click();
    // Wait for the open history's enhanced select to exist, rather than sleeping.
    await page.waitForFunction(() => document.querySelector("[data-address-history] select")?.tomselect);
    results.card = await page.evaluate(() => {
      const form = document.querySelector("form");
      const employee = form.elements.card_employees;
      const equipment = form.elements.card_equipment;
      const direction = form.elements.direction;
      const panel = document.querySelector("[data-address-panel=employees]");
      const other = document.querySelector("[data-address-panel=equipment]");
      const history = panel.querySelector("[data-address-history]");
      const select = history.querySelector("select");
      const date = history.querySelector("input[type=date]");
      date.value = "2026-03-01";
      date.dispatchEvent(new Event("change", {bubbles: true}));
      const before = employee.value;
      select.tomselect.focus_node.focus();
      const initialFocus = document.activeElement;
      const focusedWidget = select.tomselect.wrapper.contains(initialFocus);
      const apply = form.querySelector("[data-apply-common]");
      const states = [];
      for (const [start, end] of [["2026-01-01", ""], ["2026-01-01", "2026-01-31"], ["", ""]]) {
        form.elements.period_start.value = start;
        form.elements.period_end.value = end;
        form.elements.period_end.dispatchEvent(new Event("change", {bubbles: true}));
        states.push({
          canApply: panel.dataset.canApply, applyHidden: apply.hidden,
          historyOpen: panel.querySelector("[data-address-history]").open, payload: employee.value,
        });
      }
      const retainedNode = select === panel.querySelector("[data-address-history] select");
      const focusRetained = initialFocus === document.activeElement && focusedWidget;
      const policy = [];
      for (const value of ["", "1", "2", "3", "4"]) {
        direction.value = value;
        direction.dispatchEvent(new Event("change", {bubbles: true}));
        policy.push([value, panel.hidden, panel.querySelector("[data-address-invalid]").hidden, other.hidden]);
      }
      direction.value = "1";
      direction.dispatchEvent(new Event("change", {bubbles: true}));
      form.elements.period_start.value = "2026-01-01";
      form.elements.period_end.value = "2026-01-31";
      form.elements.period_end.dispatchEvent(new Event("change", {bubbles: true}));
      apply.click();
      return {before, states, retainedNode, focusedWidget, focusRetained, policy,
        after: employee.value, other: equipment.value};
    });
    const card = results.card;
    const row = {object_id:101, subjects:[], organization_at_id:1, department_at_id:2, affiliation_on:"2026-03-01"};
    assert.deepEqual(JSON.parse(card.before), [row]);
    assert.equal(card.retainedNode, true);
    assert.equal(card.focusedWidget, true);
    assert.equal(card.focusRetained, true);
    assert.deepEqual(card.states.map(x => [x.canApply,x.applyHidden,x.historyOpen]), [
      ["false",true,true], ["true",false,true], ["true",false,true],
    ]);
    for (const state of card.states) assert.equal(state.payload, card.before);
    assert.deepEqual(card.policy, [
      ["",false,true,true], ["1",false,true,false], ["2",false,false,true],
      ["3",false,false,true], ["4",false,true,false],
    ]);
    assert.deepEqual(JSON.parse(card.after), [{
      ...row, period_start:"2026-01-01", period_end:"2026-01-31",
      subjects:[{code:"ts_hours",period_start:"2026-01-01",period_end:"2026-01-31"}],
    }]);
    assert.deepEqual(JSON.parse(card.other), []);

    await page.goto(root + "/lifecycle");
    results.sync = await page.evaluate(() => {
      const select = document.querySelector("#swapped");
      const widget = select.tomselect;
      let changes = 0;
      select.addEventListener("change", () => changes++);
      const selected = widget.getItem("a");
      const nativeOption = select.querySelector("option[value=b]");
      if (!nativeOption || select.value !== "a" || !selected) throw new Error("Invalid sync fixture");
      nativeOption.disabled = true;
      widget.updateOption("b", {...widget.options.b, disabled:true});
      widget.refreshOptions(false);
      const explicit = {disabled:widget.options.b.disabled, sameSelected:selected === widget.getItem("a"), value:select.value, changes};
      nativeOption.disabled = false;
      widget.updateOption("b", {...widget.options.b, disabled:false});
      widget.refreshOptions(false);
      const prior = widget.getItem("a");
      nativeOption.disabled = true;
      widget.sync();
      widget.refreshOptions(false);
      return {explicit, native:{disabled:widget.options.b.disabled, sameSelected:prior === widget.getItem("a"), value:select.value, changes}};
    });
    assert.equal(results.sync.explicit.disabled, true);
    assert.equal(results.sync.native.disabled, true);
    assert.equal(results.sync.explicit.sameSelected, true);
    assert.equal(results.sync.native.sameSelected, false);
    assert.equal(results.sync.explicit.value, results.sync.native.value);
    assert.equal(results.sync.explicit.changes, results.sync.native.changes);

    results.lifecycle = await page.evaluate(() => {
      window.timeline = [];
      window.old = document.querySelector("#swapped");
      htmx.onLoad(el => timeline.push(["onLoad",el.id,el.tagName]));
      document.addEventListener("htmx:before:cleanup", event => timeline.push(["cleanup",event.target.id]));
      document.addEventListener("htmx:after:settle", event => timeline.push(["settle",...(event.detail.newContent || []).map(el => el.id)]));
      return {powered:old.hasAttribute("data-htmx-powered"), widget:!!old.tomselect};
    });
    await page.locator("#go").click();
    await page.waitForFunction(() => window.timeline.some(event => event[0] === "settle"));
    Object.assign(results.lifecycle, await page.evaluate(() => ({
      timeline, oldDestroyed:!old.tomselect, newInitialized:!!document.querySelector("#swapped").tomselect,
      wrappers:document.querySelectorAll(".ts-wrapper").length,
    })));
    assert.equal(results.lifecycle.powered, false);
    assert.equal(results.lifecycle.oldDestroyed, true);
    assert.equal(results.lifecycle.newInitialized, true);
    assert.equal(results.lifecycle.wrappers, 1);
    assert.equal(results.lifecycle.timeline.some(event => event[0] === "cleanup" && event[1] === "swapped"), false);
    assert.deepEqual(errors, []);
    console.log("Native component regression: PASS");
  } finally {
    results.errors = errors;
    fs.writeFileSync(path.join(evidence, "native-component-regression.json"), JSON.stringify(results,null,2));
    await page.close();
    server.close();
  }
};
