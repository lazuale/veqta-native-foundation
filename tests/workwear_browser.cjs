/* Синтетическая приёмка массового подбора и регистрации в GitHub Actions. */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");
const designGeometry = require("./design_geometry.cjs");
const designResults = [];
const root = "http://127.0.0.1:8766";
const evidence = process.env.EVIDENCE;
const seed = JSON.parse(fs.readFileSync(path.join(evidence, "workwear-browser-fixture.json"), "utf8"));

async function main() {
  const browser = await chromium.launch({executablePath: process.env.CHROME_BIN, headless: true});
  try {
    const page = await browser.newPage({viewport: {width: 1366, height: 768}, locale: "ru-RU"});
    page.setDefaultTimeout(15000);
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(root + "/login/");
    await page.locator("#id_username").fill("nf-workwear-browser");
    await page.locator("#id_password").fill("NF-ci-workwear-only-2026!");
    await Promise.all([page.waitForNavigation(), page.getByRole("button", {name: "Войти"}).click()]);
    await page.getByRole("link", {name: "Спецодежда", exact: true}).click();
    // Реестр использует один контракт полной страницы и частичного ответа.
    await page.getByRole("link", {name: "Новая заявка", exact: false}).click();
    await page.getByRole("heading", {name: "Новая заявка на СИЗ"}).waitFor();
    await page.locator("#action-modal.show select[name=organization]").waitFor({state: "attached"});
    await page.screenshot({path: path.join(evidence, "workwear-create-1366.png")});
    await page.getByRole("button", {name: "Отмена", exact: true}).click();
    await page.locator("#action-modal").waitFor({state: "hidden"});
    await page.locator("#workwear-results").waitFor();
    for (const [width, height] of [[1024,768],[1366,768],[1440,900],[1920,1080]]) {
      await page.setViewportSize({width,height});
      await designGeometry(page, "workwear", designResults);
      await page.screenshot({path: path.join(evidence,"workwear-registry-"+width+".png")});
    }
    await page.setViewportSize({width:1366,height:768});
    const [registryResponse] = await Promise.all([
      page.waitForResponse(response => {
        const url = new URL(response.url());
        return url.pathname === "/workwear/" &&
          url.searchParams.get("q") === String(seed.request_id) &&
          response.request().headers()["hx-request"] === "true";
      }),
      page.locator("#workwear-results input[name=q]").fill(String(seed.request_id)),
    ]);
    assert.equal(registryResponse.status(), 200);
    assert.ok((await registryResponse.text()).includes('id="workwear-results"'));
    await page.waitForFunction(id =>
      new URL(location.href).searchParams.get("q") === String(id) &&
      document.querySelector("#workwear-results input[name=q]")?.value === String(id),
      seed.request_id
    );
    await page.screenshot({path: path.join(evidence, "workwear-registry-1366.png")});
    await page.getByRole("link", {name: "№ " + seed.request_id, exact: true}).click();
    await page.getByRole("link", {name: "Добавить сотрудников", exact: true}).click();
    await page.locator("#workwear-preview").waitFor();
    await page.waitForFunction(() => !!document.querySelector("#workwear-employees")?.tomselect);
    // A08: проверяем реальный ввод в оба коротких справочника, включая родителя.
    await page.getByRole("button", {name:"Подобрать по группе"}).click();
    const department = page.locator("#pick_department + .ts-wrapper");
    await department.locator(".ts-control").click();
    await department.locator(".dropdown-input").fill("ОРЕЛ");
    const departmentRows = department.locator(".ts-dropdown [data-selectable]");
    await page.waitForFunction(() => {
      const rows = document.querySelectorAll("#pick_department + .ts-wrapper .ts-dropdown [data-selectable]");
      return rows.length === 1 && rows[0].textContent.includes("Орёл — учебное управление");
    });
    await departmentRows.first().click();
    assert.equal(await page.locator("#pick_department").inputValue(), String(seed.group_root));
    await page.locator("input[name=group]").check();
    await page.getByText("Однозначно найдено: 2", {exact:true}).waitFor();
    const position = page.locator("#pick_position + .ts-wrapper");
    await position.locator(".ts-control").click();
    await position.locator(".dropdown-input").fill("не существует");
    await position.getByText("Ничего не найдено", {exact:true}).waitFor();
    await position.locator(".dropdown-input").fill("МЕХАН");
    await position.locator(".ts-dropdown [data-selectable]").filter({hasText:"Слесарь-механик"}).click();
    assert.equal(await page.locator("#pick_position").inputValue(), String(seed.mechanic));
    await page.getByText("Однозначно найдено: 1", {exact:true}).waitFor();
    await page.screenshot({path:path.join(evidence,"a08-group-search-1366.png")});
    await page.locator("[data-clear-people]").click();
    await page.getByRole("button", {name:"Подобрать по группе"}).click();
    console.log("PASS A08: Cyrillic/ё department search, parent subtree, small position picker, combined filters");
    // Ввод через штатный компонент, реальный удалённый поиск, выбранное значение.
    // dropdown_input переносит поле в раскрывающуюся панель. Ждём именно
    // доступного поля ввода, а не только завершения монтирования Tom Select.
    await page.locator("#workwear-employees + .ts-wrapper .ts-control").click();
    const input = page.locator(".ts-dropdown:visible input.dropdown-input");
    await input.waitFor({state: "visible"});
    // Первый запрос намеренно неуспешен; повтор того же текста должен уйти в сеть.
    const retryUrl = url => url.pathname === "/workwear/" + seed.request_id + "/employees/" &&
      url.searchParams.get("q") === "SYN003";
    await page.route(retryUrl, route => route.fulfill({status:503, body:"unavailable"}), {times:1});
    await input.fill("SYN003");
    await page.getByText("Поиск недоступен. Повторите запрос.", {exact:true}).waitFor();
    await input.fill("");
    const [retryResponse] = await Promise.all([
      page.waitForResponse(response => response.url().includes("/employees/?q=SYN003") && response.status() === 200),
      input.fill("SYN003"),
    ]);
    assert.equal((await retryResponse.json()).results.length,1);
    await page.locator(".ts-dropdown .option").filter({hasText:"Сидоров Сидор Сидорович"}).waitFor();
    const [nameResponse] = await Promise.all([
      page.waitForResponse(response => {
        const url = new URL(response.url());
        return url.pathname === "/workwear/" + seed.request_id + "/employees/" &&
          url.searchParams.get("q") === "ПЕТРОВИЧ ПЕТР";
      }),
      input.fill("ПЕТРОВИЧ ПЕТР"),
    ]);
    assert.equal(nameResponse.status(), 200);
    assert.equal((await nameResponse.json()).results.length, 1);
    await page.locator(".ts-dropdown .option").filter({hasText:"Петров Пётр Петрович"}).waitFor();
    const [searchResponse] = await Promise.all([
      page.waitForResponse(response => {
        const url = new URL(response.url());
        return url.pathname === "/workwear/" + seed.request_id + "/employees/" &&
          url.searchParams.get("q") === "SYN001";
      }),
      input.fill("SYN001"),
    ]);
    assert.equal(searchResponse.status(), 200);
    assert.ok((await searchResponse.json()).results.some(row => row.text.includes("Иванов Иван Иванович")));
    await page.locator(".ts-dropdown .option").filter({hasText: "Иванов Иван Иванович"}).click();
    assert.ok(await page.locator("form[data-workwear-selection] input[name=employee_ids]").inputValue());
    assert.equal(await page.locator("#workwear-employees").evaluate(select => select.tomselect.settings.closeAfterSelect), false);
    // Меню остаётся открытым для следующего сотрудника; Escape закрывает его штатно.
    await page.keyboard.press("Escape");
    await page.locator(".ts-dropdown:visible").waitFor({state:"hidden"});
    await page.getByRole("button", {name: "Вставить список из Excel"}).click();
    await page.locator("textarea[name=paste]").fill("SYN002\nSYN003\nSYN002");
    await page.getByText("Однозначно найдено: 3", {exact:true}).waitFor();
    assert.equal(await page.locator("[data-new-count]").innerText(), "0");
    // Установить значения через публичный API Tom Select, без подмены формы.
    await page.locator("form[data-workwear-selection] select[name=items]").evaluate(select => {
      select.tomselect.setValue([...select.options].map(option => option.value));
    });
    await page.screenshot({path: path.join(evidence,"workwear-selection-1366.png")});
    await page.getByText("Однозначно найдено: 3", {exact:false}).waitFor();
    assert.equal(await page.locator("[data-new-count]").innerText(), "6");
    assert.equal(await page.locator("[data-repeat-count]").innerText(), "1");
    await page.locator("label[for=exceptions-repeated]").click();
    assert.ok(await page.locator("[data-duplicate-column]").first().isHidden());
    await page.locator("label[for=exceptions-all]").click();
    assert.equal(await page.locator("[data-existing-count]").innerText(), "0");
    // Исключить сотрудника и вернуть его: результат пересчитывается сервером.
    await page.getByText("Все найденные сотрудники (3)", {exact:true}).click();
    await page.locator("[data-exclude-person]").first().click();
    await page.getByText("Однозначно найдено: 2", {exact:true}).waitFor();
    assert.equal(await page.locator("[data-new-count]").innerText(), "4");
    await page.getByText("Исключены (1)", {exact:true}).click();
    await page.locator("[data-restore-person]").first().click();
    await page.getByText("Однозначно найдено: 3", {exact:true}).waitFor();
    assert.equal(await page.locator("[data-new-count]").innerText(), "6");
    for (const [width, height] of [[1024,768],[1366,768],[1440,900],[1920,1080]]) {
      await page.setViewportSize({width,height});
      await designGeometry(page, "mass", designResults);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth+1), "Горизонтальный скролл " + width);
      await page.screenshot({path: path.join(evidence,"workwear-preview-"+width+".png")});
    }
    await page.setViewportSize({width:1366,height:768});
    await Promise.all([page.waitForNavigation(), page.getByRole("button",{name:/Добавить позиции:/}).click()]);
    await page.getByText("3 сотрудников · 6 позиций", {exact:false}).waitFor();
    assert.ok(await page.locator("#workwear-card th").first().evaluate(th => th.getBoundingClientRect().width <= 52));
    await page.screenshot({path:path.join(evidence,"workwear-draft-1366.png")});
    const requestUrl = page.url();
    await page.getByRole("link", {name:"Иванов Иван Иванович", exact:true}).click();
    await page.getByRole("heading", {name:"Иванов Иван Иванович", exact:true}).waitFor();
    await page.getByText("Каска (тест)", {exact:true}).waitFor();
    await page.screenshot({path:path.join(evidence,"workwear-history-1366.png")});
    // Карточки заявки и сотрудника имеют одну координату и ширину.
    for (const [width, height] of [[1024,768],[1366,768],[1440,900],[1920,1080]]) {
      await page.setViewportSize({width,height});
      const geometry = async () => page.evaluate(() => {
        const heading = document.querySelector(".page-heading");
        const card = document.querySelector("#main .card");
        return [heading.getBoundingClientRect().left, card.getBoundingClientRect().left,
                card.getBoundingClientRect().width];
      });
      const employeeUrl = page.url();
      const employee = await geometry();
      await designGeometry(page, "employee", designResults);
      await page.screenshot({path:path.join(evidence, "workwear-history-"+width+".png")});
      await page.goto(requestUrl);
      const requestCard = await geometry();
      await designGeometry(page, "request", designResults);
      await page.screenshot({path:path.join(evidence, "workwear-draft-"+width+".png")});
      employee.forEach((value, i) => assert.ok(Math.abs(value-requestCard[i]) <= 1,
        "Единая геометрия карточек: " + width + " " + i));
      await page.goto(employeeUrl);
    }
    await page.setViewportSize({width:1366,height:768});
    await page.goto(requestUrl);
    // Повторное назначение существующих позиций не должно менять состав.
    await page.locator("[data-member]").first().check();
    await page.getByRole("button", {name: "Назначить СИЗ выбранным"}).click();
    await page.locator("#workwear-preview").waitFor();
    await page.waitForFunction(() => document.querySelector("#workwear-employees")?.tomselect?.items?.length === 1);
    await page.locator("form[data-workwear-selection] select[name=items]").evaluate(select => {
      select.tomselect.setValue([...select.options].map(option => option.value));
    });
    await page.locator("[data-existing-count]").waitFor();
    assert.equal(await page.locator("[data-existing-count]").innerText(), "2");
    assert.equal(await page.locator("[data-new-count]").innerText(), "0");
    assert.ok(await page.getByRole("button", {name: /Добавить позиции:/}).isDisabled());
    await page.screenshot({path: path.join(evidence,"workwear-duplicates-1366.png")});
    await page.goto(requestUrl);
    // Удалить две позиции у одного выбранного сотрудника через HTMX.
    await page.locator("[data-member]").first().check();
    await page.getByRole("button", {name: "Убрать позиции", exact: true}).click();
    await page.locator("form[data-workwear-remove] input[name=all_items]").check();
    const [removed] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith("/remove/") && response.request().method() === "POST"),
      page.getByRole("button",{name:"Убрать",exact:true}).click(),
    ]);
    assert.equal(removed.status(), 200);
    assert.ok((await removed.text()).includes("Удалено строк: 2."), "Сервер не подтвердил удаление двух строк");
    await page.getByText("Удалено строк: 2.", {exact:true}).waitFor();
    await page.getByText("2 сотрудников · 4 позиций", {exact:false}).waitFor();
    await page.screenshot({path:path.join(evidence,"workwear-removed-1366.png")});
    await page.getByRole("link",{name:"Зарегистрировать заявку",exact:true}).click();
    await page.locator("#action-modal.show").waitFor();
    await page.screenshot({path:path.join(evidence,"workwear-register-1366.png")});
    await page.getByRole("button",{name:"Зарегистрировать",exact:true}).click();
    await page.locator("#action-modal").waitFor({state:"hidden"});
    await page.locator(".modal-backdrop").waitFor({state:"detached"});
    await page.getByText("Зарегистрирована",{exact:true}).waitFor();
    assert.equal(await page.locator("[data-workwear-selection]").count(),0);
    for (const width of [1024,1366,1440,1920]) {
      await page.setViewportSize({width,height:900});
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth+1), "Горизонтальный скролл страницы " + width);
      await page.screenshot({path:path.join(evidence,"workwear-registered-"+width+".png")});
    }
    // Проверяем массовый сценарий на независимых черновиках, а не только на трёх сотрудниках.
    await page.setViewportSize({width:1366,height:768});
    for (const count of [50,100,500]) {
      await page.goto(root + "/workwear/" + seed.mass_requests[count] + "/");
      await page.getByRole("link", {name:"Добавить сотрудников",exact:true}).click();
      await page.locator("#workwear-preview").waitFor();
      await page.getByRole("button", {name:"Вставить список из Excel"}).click();
      await page.locator("textarea[name=paste]").fill(Array.from({length:count}, (_, index) =>
        "BULK" + String(index+1).padStart(4,"0")).join("\n"));
      await page.locator("form[data-workwear-selection] select[name=items]").evaluate(select => {
        select.tomselect.setValue([...select.options].map(option => option.value));
      });
      await page.getByText("Однозначно найдено: " + count, {exact:true}).waitFor();
      assert.equal(await page.locator("[data-new-count]").innerText(), String(count*2));
      assert.equal(await page.locator("[data-existing-count]").innerText(), "0");
      if (count === 500) await page.screenshot({path:path.join(evidence,"workwear-mass-500-1366.png")});
      await Promise.all([page.waitForNavigation(), page.getByRole("button",{name:/Добавить позиции:/}).click()]);
      await page.getByText(count + " сотрудников · " + count*2 + " позиций", {exact:false}).waitFor();
    }
    // Импорт: штатный multipart, выбранные файлы не сбрасываются при проверке.
    const adminPage = await browser.newPage({viewport:{width:1366,height:768},locale:"ru-RU"});
    adminPage.on("pageerror", error => errors.push(error.message));
    const importUrl = root + "/admin/catalogs/catalogimport/import/";
    await adminPage.goto(importUrl);
    await adminPage.locator("#id_username").fill("nf-catalog-browser");
    await adminPage.locator("#id_password").fill("NF-ci-catalog-only-2026!");
    await adminPage.locator("input[type=submit]").click();
    await adminPage.locator("#catalog-import").waitFor();
    const id = n => "10000000-0000-0000-0000-" + String(n).padStart(12,"0");
    const csv = {
      positions: "extId;name\n" + id(1) + ";Учебная должность импорта\n",
      units: "extId;code;name;parentExtId;orgExtId;orgName\n" + id(2) + ";CI;Учебное подразделение импорта;NULL;" + id(3) + ";Учебное юрлицо импорта\n",
      employees: "extId;tabNumber;name;schedule;positionExtId;unitExtId;orgExtId;orgName\n" + id(4) + ";CI-001;Синтетический сотрудник;5/2;" + id(1) + ";" + id(2) + ";" + id(3) + ";Учебное юрлицо импорта\n",
      equipment: "extId;name;type;govNumber;invNumber;unitExtId;orgExtId;orgName\n" + id(5) + ";Синтетическая техника;Учебная;NULL;CI-001;" + id(2) + ";" + id(3) + ";Учебное юрлицо импорта\n"
    };
    for (const [key, content] of Object.entries(csv)) {
      await adminPage.locator("#id_" + key).setInputFiles({
        name:key + ".csv",mimeType:"text/csv",buffer:Buffer.from(content)
      });
    }
    await adminPage.locator("#import-preview").click();
    await adminPage.getByRole("button",{name:"Принять комплект",exact:true}).waitFor();
    assert.equal(await adminPage.locator("input[type=file]").evaluateAll(
      inputs => inputs.filter(input => input.files.length===1).length
    ),4);
    await adminPage.screenshot({path:path.join(evidence,"catalog-import-preview-1366.png"),fullPage:true});
    await adminPage.locator("#id_equipment").setInputFiles({
      name:"equipment.csv",mimeType:"text/csv",buffer:Buffer.from(csv.equipment)
    });
    assert.equal(await adminPage.getByRole("button",{name:"Принять комплект",exact:true}).count(),0);
    await adminPage.locator("#import-preview").click();
    await adminPage.getByRole("button",{name:"Принять комплект",exact:true}).click();
    await adminPage.waitForURL("**/admin/catalogs/catalogimport/");
    await adminPage.locator("#result_list tbody tr").first().locator("th a").click();
    await adminPage.getByRole("heading",{name:"Итоги импорта",exact:true}).waitFor();
    assert.equal(await adminPage.getByRole("link",{name:"История",exact:true}).count(),0);
    await adminPage.screenshot({path:path.join(evidence,"catalog-import-protocol-1366.png"),fullPage:true});
    await adminPage.close();
    console.log("PASS: импорт CSV, проверка без сброса файлов, аннулирование подтверждения, приём и протокол");
    assert.equal(designResults.length, 16);
    fs.writeFileSync(path.join(evidence, "workwear-design-geometry.json"), JSON.stringify(designResults, null, 2));
    assert.deepEqual(errors,[]);
    console.log("PASS: общая форма, HTMX-реестр, удалённый поиск, вставка списка, массовое добавление, HTMX-удаление, регистрация и desktop reflow");
  } finally { await browser.close(); }
}
main().catch(error => {console.error(error); process.exitCode = 1;});
