// P2: явная категория карточки, критерии и адресные связи при настольных размерах окна.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const root = "http://127.0.0.1:8766";
const evidence = process.env.EVIDENCE;
const seed = JSON.parse(fs.readFileSync(path.join(evidence, "browser-fixture.json"), "utf8"));

async function choose(page, select, value, query) {
  const wrapper = page.locator(select + " + .ts-wrapper");
  // У заполненного поля множественного выбора в центре может быть метка;
  // стрелка списка Tom Select служит надёжной целью для повторного открытия.
  // Показ необязательного поля переводит фокус в Tom Select и может сразу открыть список.
  const control = wrapper.locator(".ts-control");
  if (!await wrapper.locator(".ts-dropdown").isVisible()) {
    const bounds = await control.boundingBox();
    assert.ok(bounds && bounds.width > 32);
    await control.click({position:{x:bounds.width-16,y:bounds.height/2}});
  }
  if (query) await wrapper.locator(".dropdown-input").fill(query);
  await wrapper.locator('.ts-dropdown [data-selectable][data-value="' + value + '"]').click();
  // Список множественного выбора намеренно остаётся открытым; выходим перед следующим полем.
  await page.keyboard.press("Escape");
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    await require("./native_component_regression.cjs")(browser, evidence);
    const page = await browser.newPage({ viewport: { width: 1366, height: 768 }, locale: "ru-RU" });
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(root + "/login/");
    await page.locator("#id_username").fill("nf-browser");
    await page.locator("#id_password").fill("NF-ci-browser-only-2026!");
    await Promise.all([page.waitForNavigation(), page.getByRole("button", {name:"Войти"}).click()]);
    for (const [width,height] of [[1024,768],[1366,768],[1440,900],[1920,1080]]) {
      await page.setViewportSize({width,height});
      await page.goto(root + "/works/new/");
      const group = page.locator("#id_direction_leaf + .ts-wrapper");
      await group.locator(".ts-control").click();
      await group.locator('.ts-dropdown [data-selectable][data-value="' + seed.p2_direction + ':' + seed.p2_operation + '"]').click();
      assert.equal(await page.locator("#id_direction").inputValue(), String(seed.p2_direction));
      assert.equal(await page.locator("#id_operation_kind").inputValue(), String(seed.p2_operation));
      await choose(page, "#id_card_action", "correct");
      await choose(page, "#id_card_subjects", "ts_hours");
      await choose(page, "#id_card_systems", "one_c");
      await choose(page, "#id_card_employees_search", seed.p2_employee, "P2-001");
      assert.equal(await page.locator("[data-apply-common]").count(), 1);
      assert.equal(await page.locator('[data-card-group="scope"] #id_organizations').count(), 1);
      assert.equal(await page.locator('[data-card-group="period"] #id_period_start').count(), 1);
      await page.getByRole("button", {name:"Применить общие предметы и период к новым связям"}).click();
      const addressDetails = page.locator('[data-address-panel="employees"] > [data-address-fields] > details');
      assert.equal(await addressDetails.evaluate(el=>el.open), false);
      assert.equal(await addressDetails.locator('select[aria-label="Предметы объекта"]').count(), 0);
      await addressDetails.locator(":scope > summary").click();
      await addressDetails.locator('select[aria-label="Предметы объекта"] + .ts-wrapper').waitFor();
      const history = addressDetails.locator("[data-address-history]");
      await history.locator(":scope > summary").click();
      assert.equal(await history.evaluate(el => el.open), true);
      // Каждое расширенное поле подбора в истории сохраняет явную подпись.
      for (const select of await history.locator("select").all()) {
        const name = await select.evaluate(el => {
          const focus = el.tomselect?.focus_node;
          return focus ? document.getElementById(focus.getAttribute("aria-labelledby"))?.textContent.trim() : el.labels[0]?.textContent.trim();
        });
        assert.match(name, /на дату/);
      }
      assert.equal(await history.locator("select").count(), 2);
      // Смена общего периода обновляет сводку, не пересоздавая виджеты адресных полей.
      const historySelect = await history.locator("select").first().elementHandle();
      const addressPayload = await page.locator("#id_card_employees").inputValue();
      await page.locator("#id_period_end").dispatchEvent("change");
      assert.equal(await history.evaluate(el => el.open), true);
      assert.equal(await historySelect.evaluate(el => el.isConnected && !!el.tomselect), true);
      assert.equal(await page.locator("#id_card_employees").inputValue(), addressPayload);
      await addressDetails.locator(":scope > summary").click();
      await addressDetails.locator('select[aria-label="Предметы объекта"]').waitFor({state:"detached"});
      assert.equal(await page.locator("#id_card_equipment_search + .ts-wrapper").isVisible(), false);
      assert.equal(await page.locator("#id_card_subjects + .ts-wrapper").count(), 1);
      assert.equal(await page.locator("#id_card_equipment_search + .ts-wrapper").count(), 1);
      assert.equal(await page.locator("#id_direction + .ts-wrapper, #id_operation_kind + .ts-wrapper").count(), 0);
      assert.ok(await page.locator("#id_card_subjects").evaluate(el =>
        Object.keys(el.tomselect.options).every(key => key.startsWith("ts_"))));
      await choose(page, "#id_card_employees_search", seed.p2_employee_second, "P2-002");
      assert.equal(JSON.parse(await page.locator("#id_card_employees").inputValue()).length, 2);
      await page.locator('#id_card_employees_search + .ts-wrapper .item[data-value="' + seed.p2_employee_second + '"] .remove').click();
      await page.keyboard.press("Escape");
      const payload = JSON.parse(await page.locator("#id_card_employees").inputValue());
      assert.equal(payload[0].object_id, seed.p2_employee);
      assert.equal(payload[0].subjects[0].code, "ts_hours");
      const widthCheck = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1);
      assert.ok(widthCheck, "horizontal overflow " + width);
      await page.screenshot({path:path.join(evidence, "p2-work-" + width + ".png"),fullPage:true});
    }
    await Promise.all([page.waitForURL(/\/works\/\d+\//), page.getByRole("button",{name:"Сохранить",exact:true}).click()]);
    assert.match(page.url(), /\/works\/\d+\//);
    assert.ok((await page.locator("main").innerText()).includes("П2 Синтетический"));
    const workUrl = root + new URL(page.url()).pathname;
    await page.goto(workUrl + "attach/basis/new/");
    await page.locator('summary').filter({hasText:"К кому относится документ"}).click();
    await page.getByLabel("Уточнить адресность документа").check();
    await page.getByLabel(/П2 Синтетический/).check();
    await page.getByLabel("Отработанные часы").check();
    const subset = JSON.parse(await page.locator("#id_address_subset").inputValue());
    assert.equal(subset.employees[0].object_id, seed.p2_employee);
    assert.deepEqual(subset.employees[0].subjects, ["ts_hours"]);
    await page.screenshot({path:path.join(evidence, "p2-inline-address.png"),fullPage:true});
    await page.goto(workUrl);
    // Завершённая работа и самостоятельный документ используют одни компоненты.
    for (const route of ["/works/done/", "/documents/new/"]) {
      await page.goto(root + route);
      await choose(page, "#id_direction_leaf", seed.p2_direction + ":" + seed.p2_operation);
      await choose(page, "#id_card_subjects", "ts_hours");
      await choose(page, "#id_card_employees_search", seed.p2_employee, "P2-001");
      await page.getByRole("button", {name:"Добавить технику"}).click();
      await page.locator("#id_card_equipment_search + .ts-wrapper .dropdown-input").waitFor({state:"visible"});
      await choose(page, "#id_card_equipment_search", seed.p2_equipment, "Synthetic");
      assert.equal(JSON.parse(await page.locator("#id_card_equipment").inputValue())[0].object_id, seed.p2_equipment);
      assert.equal(await page.locator("[data-apply-common]").count(), 1);
      await page.locator("[data-apply-common]").click();
      for (const collection of ["employees", "equipment"]) {
        const rows = JSON.parse(await page.locator("#id_card_" + collection).inputValue());
        assert.deepEqual(rows[0].subjects.map(item => item.code), ["ts_hours"]);
      }
      await page.screenshot({path:path.join(evidence, route.includes("documents") ? "p2-standalone-document.png" : "p2-completed-work.png"),fullPage:true});
    }
    await page.goto(root + "/works/new/");
    await page.locator("#id_direction_leaf + .ts-wrapper .ts-control").click();
    await page.locator("#id_direction_leaf + .ts-wrapper .ts-dropdown [data-selectable]").filter({hasText:"Допуски и отстранения"}).click();
    await page.keyboard.press("Escape");
    assert.equal(await page.locator('[data-address-panel="employees"]').isVisible(), false);
    assert.equal(await page.locator('[data-address-panel="equipment"]').isVisible(), false);
    // Реестр фильтруется по каноническому целочисленному полю через HTMX.
    for (const [route, filters] of [["/works/", "#work-filters"], ["/documents/", "#document-filters"]]) {
      await page.goto(root + route);
      await page.locator('button[data-bs-target="' + filters + '"]').click();
      const filtered = page.waitForURL(url => url.searchParams.get("employee_id") === String(seed.p2_employee));
      await choose(page, "#id_employee_id_name", seed.p2_employee, "P2-001");
      await filtered;
      await page.locator("#id_employee_id_name + .ts-wrapper .item").waitFor();
      assert.equal(await page.locator("#id_employee_id").inputValue(), String(seed.p2_employee));
      assert.equal(await page.locator("#id_employee_id_name + .ts-wrapper").count(), 1);
      const clear = page.locator("#id_employee_id_name + .ts-wrapper button.clear-button");
      await clear.focus();
      await page.keyboard.press(route === "/works/" ? "Enter" : "Space");
      await page.waitForFunction(() => !document.querySelector("#id_employee_id")?.value && !new URL(location.href).searchParams.get("employee_id"));
    }
    assert.deepEqual(errors, []);
    console.log("PASS P2 grouped leaf, subject, employee mapping, four desktop geometries and save");
  } finally { await browser.close(); }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
