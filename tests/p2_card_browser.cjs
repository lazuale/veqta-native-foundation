// P2: explicit card category, criteria and address mappings at desktop viewports.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const root = "http://127.0.0.1:8766";
const evidence = process.env.EVIDENCE;
const seed = JSON.parse(fs.readFileSync(path.join(evidence, "browser-fixture.json"), "utf8"));

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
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
      await page.locator("#id_card_action").selectOption("correct");
      await page.locator("#id_card_subjects").selectOption("ts_hours");
      await page.locator("#id_card_systems").selectOption("one_c");
      await page.locator("#id_card_employees_search").fill("P2-001");
      await page.getByRole("button", {name:/П2 Синтетический/}).click();
      await page.getByLabel("Предметы объекта").selectOption("ts_hours");
      const payload = JSON.parse(await page.locator("#id_card_employees").inputValue());
      assert.equal(payload[0].object_id, seed.p2_employee);
      assert.equal(payload[0].subjects[0].code, "ts_hours");
      const widthCheck = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1);
      assert.ok(widthCheck, "horizontal overflow " + width);
      await page.screenshot({path:path.join(evidence, "p2-work-" + width + ".png"),fullPage:true});
    }
    await Promise.all([page.waitForNavigation(), page.getByRole("button",{name:"Сохранить",exact:true}).click()]);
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
    assert.deepEqual(errors, []);
    console.log("PASS P2 grouped leaf, subject, employee mapping, four desktop geometries and save");
  } finally { await browser.close(); }
}
main().catch(error => { console.error(error); process.exitCode = 1; });
