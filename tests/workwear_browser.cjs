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

// Реальная внутренняя прокрутка: проверяем положение и перекрытие строк шапкой.
async function checkSticky(page, selector, kind) {
  for (const [width,height] of [[1024,768],[1366,768],[1440,900],[1920,1080]]) {
    await page.setViewportSize({width,height});
    const wrapper = page.locator(selector);
    await wrapper.scrollIntoViewIfNeeded();
    const state = await wrapper.evaluate(el => {
      el.scrollTop = 137;
      const header = el.querySelector("thead"), box = el.getBoundingClientRect();
      const head = header.getBoundingClientRect();
      const hit = document.elementFromPoint(head.left + 20, head.top + head.height / 2);
      return {scroll:el.scrollTop, distance:Math.abs(head.top-box.top-el.clientTop),
        background:getComputedStyle(header).backgroundColor, headerOnTop:header.contains(hit)};
    });
    assert.ok(state.scroll > 0, `${kind}: no scroll ${width}`);
    assert.ok(state.distance <= 2, `${kind}: header offset ${width}: ${state.distance}`);
    assert.notEqual(state.background, "rgba(0, 0, 0, 0)");
    assert.ok(state.headerOnTop, `${kind}: header behind rows ${width}`);
    await page.screenshot({path:path.join(evidence,`a08r-${kind}-${width}.png`)});
    await wrapper.evaluate(el => el.scrollTop = 0);
  }
  await page.setViewportSize({width:1366,height:768});
}
async function waitPreview(page, count, newCount) {
  await page.waitForFunction(({count,newCount}) => {
    const target = document.querySelector("#workwear-preview");
    return target && !target.inert &&
      target.querySelector("[data-preview-selected]")?.dataset.previewSelected === String(count) &&
      target.querySelector("[data-new-count]")?.textContent.trim() === String(newCount);
  }, {count,newCount});
}

// Acceptance-only paired stylesheet replay on the same settled product DOM.
async function visualPair(page, name) {
  const base = process.env.VEQTA_VISUAL_BASE;
  if (!base) return;
  const {execFileSync} = require("node:child_process");
  const {createHash} = require("node:crypto");
  const files = ["veqta.min.css", "accessibility.css"];
  const css = files.map(file => execFileSync("git", ["show", base + ":static/veqta/" + file], {encoding:"utf8", maxBuffer:1024*1024}));
  const take = suffix => page.screenshot({
    path:path.join(evidence, "cr-n06-5-" + name + "-" + suffix + ".png"),
    animations:"disabled", caret:"hide",
  });
  const digest = bytes => createHash("sha256").update(bytes).digest("hex");
  const links = await page.evaluate(files => files.map(file => {
    const link = [...document.querySelectorAll('link[rel="stylesheet"]')].find(el => new URL(el.href).pathname.endsWith("/veqta/" + file));
    if (!link || link.disabled || !link.sheet) throw new Error("Missing stylesheet " + file);
    const replay = new URL(link.href);
    replay.searchParams.set("cr-n06-5", "main");
    return {href:link.href,replay:replay.href};
  }), files);
  const settle = () => page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });
  await page.mouse.move(0,0);
  await settle();
  const candidate = await take("candidate");
  const handlers = links.map((_,i) => route => route.fulfill({status:200,contentType:"text/css",body:css[i]}));
  let baseline;
  try {
    for (let i=0;i<links.length;i++) await page.route(links[i].replay, handlers[i]);
    await page.evaluate(async links => {
      for (const {href,replay} of links) {
        const original = [...document.querySelectorAll('link[rel="stylesheet"]')].find(el => el.href === href);
        const copy = document.createElement("link");
        copy.rel = "stylesheet";
        copy.href = replay;
        copy.dataset.visualBaseline = href;
        const loaded = new Promise((resolve,reject) => {
          copy.addEventListener("load",resolve,{once:true});
          copy.addEventListener("error",reject,{once:true});
        });
        original.after(copy);
        await loaded;
        if (!copy.sheet || copy.disabled || !copy.sheet.cssRules.length) throw new Error("Baseline stylesheet did not load " + replay);
        original.disabled = true;
      }
    }, links);
    await settle();
    baseline = await take("baseline");
  } finally {
    await page.evaluate(() => {
      for (const copy of document.querySelectorAll("link[data-visual-baseline]")) {
        copy.previousElementSibling.disabled = false;
        copy.remove();
      }
    });
    for (let i=0;i<links.length;i++) await page.unroute(links[i].replay,handlers[i]);
  }
  await settle();
  const restored = await take("restored");
  const record = {name,base,css:files.map((file,i)=>({file,sha256:digest(css[i])})),
    baseline:digest(baseline),candidate:digest(candidate),restored:digest(restored)};
  fs.writeFileSync(path.join(evidence,"cr-n06-5-" + name + ".json"),JSON.stringify(record,null,2));
  assert.equal(record.candidate,record.restored, name + ": restored screenshot");
  assert.equal(record.baseline,record.candidate, name + ": Main CSS vs candidate");
  console.log("PASS CR-N06.5 stable Workwear stylesheet A/B " + name);
}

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
    await page.locator(".modal-backdrop").waitFor({state: "detached"});
    await page.locator("#workwear-results").waitFor();
    for (const [width, height] of [[1024,768],[1366,768],[1440,900],[1920,1080]]) {
      await page.setViewportSize({width,height});
      await designGeometry(page, "workwear", designResults);
      await page.screenshot({path: path.join(evidence,"workwear-registry-"+width+".png")});
      if (width === 1024) await visualPair(page,"registry-1024");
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
    const registryRows = page.locator("#workwear-results tbody");
    const registrySearch = page.locator("#workwear-results input[name=q]");
    const previousRows = await registryRows.innerText();
    const previousUrl = page.url();
    const failedSearch = "A09-unavailable";
    await page.route(/\/workwear\/\?[^#]*q=A09-unavailable/, route => route.fulfill({
      status: 503,
      contentType: "text/html",
      body: "Сервис временно недоступен",
    }), {times: 1});
    await registrySearch.fill(failedSearch);
    await page.locator("[data-registry-error]").waitFor();
    await page.waitForFunction(() => !document.querySelector("#workwear-results-loading")?.classList.contains("htmx-request"));
    assert.equal(await registryRows.innerText(), previousRows);
    assert.equal(await registrySearch.inputValue(), failedSearch);
    assert.equal(page.url(), previousUrl);

    await registrySearch.fill("Заявка № "+seed.request_id);
    await page.waitForFunction(id =>
      new URL(location.href).searchParams.get("q") === "Заявка № "+id &&
      !document.querySelector("[data-registry-error]") &&
      document.querySelectorAll("#workwear-results tbody tr").length === 1, seed.request_id);
    console.log("PASS A09 explicit PPE request number");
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
    await waitPreview(page, 3, 0);
    // A08-R: два реальных клика, второй — пока первый POST считает предпросмотр.
    await page.getByText("Все найденные сотрудники (3)", {exact:true}).click();
    const picker = page.locator("#pick_items + .ts-wrapper");
    const previewUrl = url => url.pathname === "/workwear/" + seed.request_id + "/preview/";
    let releaseFirst, firstArrived;
    const held = new Promise(resolve => { releaseFirst = resolve; });
    const arrived = new Promise(resolve => { firstArrived = resolve; });
    await page.route(previewUrl, async route => {
      const response = await route.fetch();
      firstArrived();
      await held;
      await route.fulfill({response}).catch(() => {}); // hx-sync может отменить запрос, вытесненный более новым.
    }, {times:1});
    await page.evaluate(() => {
      window.a08rSwappedCounts = [];
      document.addEventListener("htmx:after:swap", e => {
        if (e.detail.ctx?.target?.id === "workwear-preview")
          window.a08rSwappedCounts.push(document.querySelector("[data-new-count]")?.textContent.trim());
      });
    });
    await picker.locator(".ts-control").click();
    const itemOptions = picker.locator(".ts-dropdown [data-selectable]");
    try {
      await itemOptions.filter({hasText:"Каска (тест)"}).click();
      await Promise.race([arrived, new Promise((_, reject) =>
        setTimeout(() => reject(new Error("First preview was not intercepted")), 15000).unref())]);
      assert.ok(await picker.locator(".ts-dropdown").isVisible());
      assert.ok(await picker.evaluate(el => el.contains(document.activeElement)));
      assert.ok(await page.locator("#workwear-preview").evaluate(el => el.inert));
      assert.ok(await page.locator("#workwear-preview button[type=submit]").isDisabled());
      assert.equal(await page.locator("form[data-workwear-selection]").evaluate(el => el.inert), false);
      await itemOptions.filter({hasText:"Костюм (тест)"}).click();
      assert.ok(await picker.locator(".ts-dropdown").isVisible());
      assert.ok(await page.locator("#workwear-preview").evaluate(el => el.inert));
    } finally {
      releaseFirst();
    }
    await waitPreview(page, 3, 6);
    assert.deepEqual(await page.evaluate(() => window.a08rSwappedCounts), ["6"]);
    assert.ok(await picker.locator(".ts-dropdown").isVisible());
    assert.ok(await picker.evaluate(el => el.contains(document.activeElement)));
    assert.ok(await page.locator('details[data-preview-section="known"]').evaluate(el => el.open));
    await page.screenshot({path:path.join(evidence,"a08r-multi-open-1366.png")});
    await page.keyboard.press("Escape");
    await picker.locator(".ts-dropdown").waitFor({state:"hidden"});
    await page.screenshot({path:path.join(evidence,"workwear-selection-1366.png")});
    console.log("PASS A08-R: real checkbox clicks during pending preview, stale response blocked and details retained");
    assert.equal(await page.locator("[data-repeat-count]").innerText(), "1");
    await page.locator("label[for=exceptions-repeated]").click();
    assert.ok(await page.locator("[data-duplicate-column]").first().isHidden());
    await page.locator("label[for=exceptions-all]").click();
    assert.equal(await page.locator("[data-existing-count]").innerText(), "0");
    // Исключить сотрудника и вернуть его: результат пересчитывается сервером.
    assert.ok(await page.locator('details[data-preview-section="known"]').evaluate(el => el.open));
    await page.locator("[data-exclude-person]").first().click();
    await page.getByText("Однозначно найдено: 2", {exact:true}).waitFor();
    assert.equal(await page.locator("[data-new-count]").innerText(), "4");
    assert.ok(await page.locator('details[data-preview-section="known"]').evaluate(el => el.open));
    await page.getByText("Исключены (1)", {exact:true}).click();
    await page.locator("[data-restore-person]").first().click();
    await page.getByText("Однозначно найдено: 3", {exact:true}).waitFor();
    assert.equal(await page.locator("[data-new-count]").innerText(), "6");
    for (const [width, height] of [[1024,768],[1366,768],[1440,900],[1920,1080]]) {
      await page.setViewportSize({width,height});
      await page.evaluate(() => window.scrollTo(0, 0));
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
    const native = await browser.newContext({javaScriptEnabled:false, storageState:await page.context().storageState()});
    try {
      const nativePage = await native.newPage();
      await nativePage.goto(requestUrl);
      assert.equal(await nativePage.locator("[data-select-page]").isVisible(), false);
      const row = nativePage.locator("[data-member]").first();
      const selectedId = await row.inputValue();
      await row.press("Space");
      await nativePage.getByRole("button", {name: "Назначить СИЗ выбранным"}).press("Enter");
      await nativePage.locator("#workwear-preview").waitFor();
      assert.equal(await nativePage.locator("#pick_employee_ids").inputValue(), selectedId);
    } finally {
      await native.close();
    }
    await page.locator("[data-member]").first().check();
    await page.getByRole("button", {name: "Назначить СИЗ выбранным"}).click();
    await page.locator("#workwear-preview").waitFor();
    await page.waitForFunction(() => document.querySelector("#workwear-employees")?.tomselect?.items?.length === 1);
    await page.locator("form[data-workwear-selection] select[name=items]").evaluate(select => {
      select.tomselect.setValue([...select.options].map(option => option.value));
    });
    await page.waitForFunction(() => {
      const target = document.querySelector("#workwear-preview");
      return !target.inert && target.querySelector("[data-existing-count]")?.textContent.trim() === "2";
    });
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
      page.getByRole("button",{name:"Убрать",exact:true}).press("Enter"),
    ]);
    assert.equal(removed.status(), 200);
    assert.ok((await removed.text()).includes("Удалено строк: 2."), "Сервер не подтвердил удаление двух строк");
    await page.getByText("Удалено строк: 2.", {exact:true}).waitFor();
    await page.waitForFunction(() => document.activeElement?.matches("[data-composition-heading]"));
    await page.getByText("2 сотрудников · 4 позиций", {exact:false}).waitFor();
    await page.screenshot({path:path.join(evidence,"workwear-removed-1366.png")});
    await page.getByRole("link",{name:"Зарегистрировать заявку",exact:true}).click();
    await page.locator("#action-modal.show").waitFor();
    await page.waitForFunction(() => {
      const modal = document.querySelector("#action-modal.show");
      const dialog = modal?.querySelector(".modal-dialog");
      const backdrop = document.querySelector(".modal-backdrop.show");
      return modal && dialog && backdrop &&
        getComputedStyle(modal).opacity === "1" &&
        getComputedStyle(dialog).transform === "none" &&
        getComputedStyle(backdrop).opacity === "0.5";
    });
    await page.screenshot({path:path.join(evidence,"workwear-register-1366.png")});
    await visualPair(page,"register-1366");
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
      await waitPreview(page, count, count*2);
      assert.equal(await page.locator("[data-existing-count]").innerText(), "0");
      if (count === 50) {
        await page.getByText("Все найденные сотрудники (50)", {exact:true}).click();
        await checkSticky(page, 'details[data-preview-section="known"] .table-responsive', "preview-scroll");
        for (const [width,height] of [[1024,768],[1366,768],[1440,900],[1920,1080]]) {
          await page.setViewportSize({width,height});
          const itemPicker = page.locator("#pick_items + .ts-wrapper");
          // При заполненном поле клик в центре может попасть в тег,
          // а не в переключатель меню. Открываем правую стрелку.
          const control = itemPicker.locator(".ts-control");
          const bounds = await control.boundingBox();
          await control.click({position:{x:bounds.width-16,y:bounds.height/2}});
          await itemPicker.locator(".ts-dropdown").waitFor({state:"visible"});
          const helmet = itemPicker.locator(".ts-dropdown [data-selectable]").filter({hasText:"Каска (тест)"});
          await helmet.click();
          await waitPreview(page, 50, 50);
          assert.ok(await itemPicker.locator(".ts-dropdown").isVisible());
          assert.ok(await itemPicker.evaluate(el => el.contains(document.activeElement)));
          await helmet.click();
          await waitPreview(page, 50, 100);
          assert.ok(await itemPicker.locator(".ts-dropdown").isVisible());
          assert.ok(await page.locator('details[data-preview-section="known"]').evaluate(el => el.open));
          await page.screenshot({path:path.join(evidence,`a08r-multi-${width}.png`)});
          await page.keyboard.press("Escape");
          await itemPicker.locator(".ts-dropdown").waitFor({state:"hidden"});
        }
        await page.setViewportSize({width:1366,height:768});
      }
      if (count === 500) await page.screenshot({path:path.join(evidence,"workwear-mass-500-1366.png")});
      await Promise.all([page.waitForNavigation(), page.getByRole("button",{name:/Добавить позиции:/}).click()]);
      await page.getByText(count + " сотрудников · " + count*2 + " позиций", {exact:false}).waitFor();
    }
    await page.goto(root + "/workwear/employees/" + seed.history_employee + "/history/");
    await checkSticky(page, "#main .table-responsive", "history-scroll");
    console.log("PASS A08-R: opaque sticky headers under real scroll at all four desktop viewports");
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
    await adminPage.getByText("Сотрудники — Добавлены (1)",{exact:true}).click();
    assert.ok(await adminPage.locator(".catalog-delta th[scope=row]").filter({hasText:/^Синтетический сотрудник/}).isVisible());
    assert.equal(await adminPage.locator("input[type=file]").evaluateAll(
      inputs => inputs.filter(input => input.files.length===1).length
    ),4);
    await adminPage.screenshot({path:path.join(evidence,"catalog-import-preview-1366.png"),fullPage:true});
    await adminPage.locator("#id_equipment").setInputFiles({
      name:"equipment.csv",mimeType:"text/csv",buffer:Buffer.from(csv.equipment)
    });
    assert.equal(await adminPage.getByRole("button",{name:"Принять комплект",exact:true}).count(),0);
    await adminPage.locator("#import-preview").click();
    const acceptButton = adminPage.getByRole("button",{name:"Принять комплект",exact:true});
    await acceptButton.waitFor();
    const complete = adminPage.locator('input[name="complete_snapshot"]');
    await acceptButton.click();
    assert.equal(adminPage.url(), importUrl);
    assert.equal(await complete.evaluate(el => el.validity.valueMissing), true);
    await complete.check();
    assert.equal(await acceptButton.count(), 1);
    await Promise.all([adminPage.waitForURL("**/admin/catalogs/catalogimport/"), acceptButton.click()]);
    await adminPage.locator("#result_list tbody tr").first().locator("th a").click();
    await adminPage.getByRole("heading",{name:"Итоги импорта",exact:true}).waitFor();
    assert.equal(await adminPage.getByRole("link",{name:"История",exact:true}).count(),0);
    await adminPage.screenshot({path:path.join(evidence,"catalog-import-protocol-1366.png"),fullPage:true});
    await adminPage.goto(importUrl);
    csv.employees = csv.employees.replace(id(4),id(6)).replace("CI-001;Синтетический сотрудник","CI-002;Новый синтетический сотрудник");
    for (const [key, content] of Object.entries(csv)) {
      await adminPage.locator("#id_" + key).setInputFiles({
        name:key + ".csv",mimeType:"text/csv",buffer:Buffer.from(content)
      });
    }
    await adminPage.locator("#import-preview").click();
    await adminPage.getByText("Сотрудники — Добавлены (1)",{exact:true}).click();
    await adminPage.getByText("Сотрудники — Выпали / деактивируются по отсутствию (1)",{exact:true}).click();
    assert.ok(await adminPage.locator(".catalog-delta th[scope=row]").filter({hasText:/^Новый синтетический сотрудник/}).isVisible());
    assert.ok(await adminPage.locator(".catalog-delta th[scope=row]").filter({hasText:/^Синтетический сотрудник/}).isVisible());
    assert.ok(await adminPage.locator(".catalog-delta[open] td").filter({hasText:/^Неактивна$/}).first().isVisible());
    for (const [width,height] of [[1024,768],[1366,768],[1440,900],[1920,1080]]) {
      await adminPage.setViewportSize({width,height});
      await adminPage.screenshot({path:path.join(evidence,`a10-catalog-delta-${width}.png`),fullPage:true});
    }
    await complete.check();
    await Promise.all([adminPage.waitForURL("**/admin/catalogs/catalogimport/"), acceptButton.click()]);
    await adminPage.locator("#result_list tbody tr").first().locator("th a").click();
    await adminPage.getByText("Сотрудники — Выпали / деактивируются по отсутствию (1)",{exact:true}).click();
    assert.ok(await adminPage.locator(".catalog-delta th[scope=row]").filter({hasText:/^Синтетический сотрудник/}).isVisible());
    assert.ok(await adminPage.locator(".catalog-delta[open] td").filter({hasText:/^Неактивна$/}).first().isVisible());
    await adminPage.goto(root + "/admin/catalogs/employee/?is_active__exact=0&q=CI-001");
    assert.equal(await adminPage.getByText("Наличие в 1С", {exact:true}).count(), 0);
    const droppedEmployee = adminPage.locator("#result_list tbody tr th a").filter({hasText:/^Синтетический сотрудник$/});
    await droppedEmployee.waitFor();
    await adminPage.screenshot({path:path.join(evidence,"a10-r-inactive-employees-1920.png"),fullPage:true});
    await Promise.all([adminPage.waitForURL(/\/admin\/catalogs\/employee\/\d+\/change\//), droppedEmployee.click()]);
    const matchSection = adminPage.locator("fieldset.collapse details").filter({has:adminPage.locator("summary").filter({hasText:"Сопоставление с 1С"})});
    await matchSection.waitFor({state:"visible"});
    assert.equal(await matchSection.count(),1);
    assert.equal(await adminPage.locator("[name=last_seen_import], [name=schedule]").count(),0);
    assert.equal(await matchSection.evaluate(el => el.open),false);
    await adminPage.screenshot({path:path.join(evidence,"a10-r-employee-card-1920.png"),fullPage:true});
    await matchSection.locator("summary").click();
    assert.ok(await matchSection.getByText("GUID 1С", {exact:false}).first().isVisible());
    await adminPage.close();
    console.log("PASS A10: импорт CSV, подтверждение полноты, новый и выпавший сотрудник, приём и протокол");
    assert.equal(designResults.length, 16);
    fs.writeFileSync(path.join(evidence, "workwear-design-geometry.json"), JSON.stringify(designResults, null, 2));
    assert.deepEqual(errors,[]);
    console.log("PASS: общая форма, HTMX-реестр, удалённый поиск, вставка списка, массовое добавление, HTMX-удаление, регистрация и desktop reflow");
  } finally { await browser.close(); }
}
main().catch(error => {console.error(error); process.exitCode = 1;});
