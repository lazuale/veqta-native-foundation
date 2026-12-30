// Браузерная зависимость устанавливается только в одноразовом runner CI.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");
const designGeometry = require("./design_geometry.cjs");
const designResults = [];
const root = "http://127.0.0.1:8766";
const evidence = process.env.EVIDENCE;
const seed = JSON.parse(fs.readFileSync(path.join(evidence, "browser-fixture.json"), "utf8"));
const original = Buffer.from("VEQTA synthetic original\n");

async function selectCatalog(page, selector, value) {
  const input = page.locator(selector);
  if (await input.evaluate(el => !!el.tomselect)) {
    const wrapper = page.locator(selector + " + .ts-wrapper");
    await wrapper.locator(".ts-control").click();
    await wrapper.locator(".ts-dropdown [data-selectable][data-value='" + value + "']").click();
  } else {
    await input.selectOption(String(value));
  }
}

async function main() {
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN, headless: true });
  try {
    console.log("Chromium version:", browser.version());
    const page = await browser.newPage({ viewport: {width: 1366, height: 768}, acceptDownloads: true, locale:"ru-RU" });
    page.setDefaultTimeout(15000);
    const failures = [];
    page.on("pageerror", error => failures.push(error.message));
    const go = async url => {
      const response = await page.goto(root + url);
      assert.equal(response.status(), 200, url);
    };
    const submit = async locator => {
      await Promise.all([page.waitForNavigation(), locator.click()]);
    };
    const login = async () => {
      await go("/login/");
      if (process.argv[2] !== "restart") await page.screenshot({path:path.join(evidence,"login-1366.png")});
      await page.locator("#id_username").fill("nf-browser");
      await page.locator("#id_password").fill("NF-ci-browser-only-2026!");
      await submit(page.getByRole("button", {name: "Войти"}));
      assert.ok(page.url().includes("/works/"));
    };

    if (process.argv[2] === "restart") {
      await login();
      const fixture = JSON.parse(fs.readFileSync(path.join(evidence, "browser-original.json"), "utf8"));
      await go(fixture.url);
      const downloadPromise = page.waitForEvent("download");
      await page.getByRole("link", {name: "Скачать файл"}).click();
      const download = await downloadPromise;
      assert.deepEqual(fs.readFileSync(await download.path()), original);
      console.log("PASS fresh browser login and byte-identical download after app restart");
      return;
    }

    await login();
    console.log("PASS Django session login");
    await go("/works/?scope=all");
    await page.keyboard.press("Tab");
    assert.equal(await page.evaluate(() => document.activeElement.textContent.trim()), "К содержимому");
    await page.keyboard.press("Enter");
    await page.waitForFunction(() => document.activeElement?.id === "main");
    console.log("PASS F06 keyboard skip to main");
    const checkCharts = async () => {
      await page.waitForFunction(() => !!window.Chart?.getChart("control-trend"));
      await page.evaluate(() => document.fonts.ready);
      const actual = await page.evaluate(() => {
        const element = document.getElementById("control-trend");
        const data = JSON.parse(document.getElementById("control-trend-data").textContent);
        const chart = Chart.getChart(element);
        return {
          expected: ["registered", "completed"].map(key => data.map(row => row[key])),
          drawn: chart.data.datasets.map(item => item.data),
          visible: chart.width > 0 && chart.height > 0,
          collapsed: !document.getElementById("control-trend-fallback").open,
          labels: chart.data.datasets.map(item => item.label),
          lineStyles: chart.data.datasets.map(item => [item.tension, item.borderWidth, item.pointRadius]),
          fill: chart.data.datasets[0].fill,
          legend: chart.options.plugins.legend.labels.usePointStyle
        };
      });
      assert.deepEqual(actual.drawn, actual.expected);
      assert.ok(actual.visible && actual.collapsed);
      assert.deepEqual(actual.labels, ["Зарегистрировано", "Завершено"]);
      assert.deepEqual(actual.lineStyles, [[.2, 2, 2], [.2, 2, 2]]);
      assert.ok(actual.fill && actual.legend);
      const directions = await page.locator("[data-direction-id]").evaluateAll(items => items.map(item => {
        const progress = item.querySelector("[role=progressbar]");
        return {
          count: Number(progress.getAttribute("aria-valuenow")),
          max: Number(progress.getAttribute("aria-valuemax")),
          width: parseInt(progress.firstElementChild.style.width, 10),
        };
      }));
      assert.ok(directions.length > 0);
      for (const {count, max, width} of directions) {
        assert.equal(max, directions[0].count);
        assert.equal(width, Math.round(100 * count / max));
      }
    };

    const checkBadgeContrast = async (badge, tone) => {
      assert.ok(await badge.count() > 0, "Missing status badge: " + tone);
      const ratio = await badge.first().evaluate(element => {
        const style = getComputedStyle(element);
        const luminance = color => {
          const rgb = color.match(/[\d.]+/g).slice(0, 3).map(Number);
          const linear = rgb.map(value => {
            const c = value / 255;
            return c <= .04045 ? c / 12.92 : ((c + .055) / 1.055) ** 2.4;
          });
          return .2126 * linear[0] + .7152 * linear[1] + .0722 * linear[2];
        };
        let surface = element;
        while (surface.parentElement && getComputedStyle(surface).backgroundColor === "rgba(0, 0, 0, 0)") surface = surface.parentElement;
        const colors = [luminance(style.color), luminance(getComputedStyle(surface).backgroundColor)];
        return (Math.max(...colors) + .05) / (Math.min(...colors) + .05);
      });
      assert.ok(ratio >= 4.5, `Text contrast ${tone}: ${ratio}`);
    };

    for (const [width, height] of [[1024,768],[1366,768],[1440,900],[1920,1080]]) {
      await page.setViewportSize({width,height});
      for (const [name,url] of [["works","/works/?scope=all"],["documents","/documents/"],["card",`/works/${seed.work}/`],
            ["picker",`/works/${seed.work}/attach/basis/existing/`],["control","/control/"],["new-work","/works/new/"],["new-document","/documents/new/"],["document-card",`/documents/${seed.latest}/`]]) {
        await go(url);
        assert.ok(await page.locator(".app-navbar").isVisible(), name);
        assert.ok(await page.locator("#main").isVisible(), name);
        assert.equal(await page.locator(".app-navbar").count(), 1);
        const chrome = await page.evaluate(() => {
          const nav = document.querySelector(".app-navbar").getBoundingClientRect();
          const main = document.querySelector("#main").getBoundingClientRect();
          return {navBottom: nav.bottom, mainTop: main.top, mainWidth: main.width};
        });
        assert.ok(chrome.mainTop >= chrome.navBottom - 1 && chrome.mainWidth >= width * .85, `${name} ${width}: ${JSON.stringify(chrome)}`);
        if (name === "control") await checkCharts();
        if (name === "works") {
          assert.equal(await page.evaluate(() => typeof window.Chart), "undefined");
          const open = page.locator(".registry-table .badge.bg-primary-subtle").filter({hasText:/^Открыта$/});
          const waiting = page.locator(".registry-table .badge.bg-warning-subtle").filter({hasText:/^Ожидает ответ$/});
          await checkBadgeContrast(open, "open");
          await checkBadgeContrast(waiting, "waiting");
        }
        if (name === "card") {
          assert.ok(await page.getByText("Работа № "+seed.work,{exact:true}).isVisible());
          assert.ok(await page.getByRole("heading", {name: "Ожидаемые ответы"}).isVisible());
          assert.ok(await page.getByRole("heading", {name: "Хронология"}).isVisible());
          assert.ok(await page.getByRole("link", {name: "Записать действие"}).isVisible());
          await checkBadgeContrast(page.locator("#work-card .page-heading .badge.bg-warning-subtle"), "card waiting");
          assert.ok(await page.locator("#work-actions").isVisible());
          assert.equal(await page.locator("#work-actions .btn-primary").count(), 1);
          assert.equal(await page.locator("#work-actions").evaluate(el => el.nextElementSibling.id), "work-summary");

        }
        if (name === "document-card") {
          assert.ok(await page.getByText("Документ № "+seed.latest,{exact:true}).isVisible());
          assert.ok(await page.getByRole("link",{name:"Скачать файл",exact:true}).isVisible());
          assert.ok(await page.locator("#document-actions").isVisible());
          assert.equal(await page.locator("#document-actions .btn-primary").count(), 1);
          assert.equal(await page.locator("#document-actions").evaluate(el => el.nextElementSibling.id), "document-summary");
        }
        if (name === "new-document") {
          assert.ok(await page.getByRole("heading",{name:"Зарегистрировать документ",exact:true}).isVisible());
          assert.equal(await page.locator("#id_number").count(),0);
          assert.equal(await page.locator("#id_direction").count(),1);
          assert.equal(await page.locator("#id_operation_kind").count(),1);
        }
        if (name === "documents") {
          assert.ok(await page.getByRole("columnheader",{name:"Дата документа",exact:true}).isVisible());
          assert.ok(await page.getByRole("columnheader",{name:"Файл",exact:true}).isVisible());
          const fileButtons = await page.locator("#document-results tbody a[title='Скачать файл'], #document-results tbody a[title^='Просмотреть файл']").evaluateAll(nodes => nodes.map(node => {
            const rect = node.getBoundingClientRect();
            return [node.classList.contains("btn-text"), rect.width, rect.height, !!node.getAttribute("aria-label")];
          }));
          assert.ok(fileButtons.length > 0 && fileButtons.every(([consistent,w,h,named]) => consistent && w >= 24 && h >= 24 && named));
        }
        if (name === "picker") {
          assert.ok(await page.getByRole("heading",{name:"Выбрать документ",exact:true}).isVisible());
        }
        if (name === "works" || name === "documents") {
          const list = page.getByRole("region", {name: name === "works" ? "Список работ" : "Список документов"});
          assert.equal(await list.getAttribute("tabindex"), "0");
          assert.ok(await list.isVisible());
          await checkBadgeContrast(page.locator(".registry-table tbody tr .text-body-secondary").first(), name + " metadata");
          const label = name === "works" ? "Работа № " : "Документ № ";
          const rows = await page.locator(".registry-table tbody tr").allTextContents();
          assert.ok(rows.length > 0 && rows.every(row => row.includes(label)));
        }
        const layout = await page.evaluate(() => {
          const main = document.querySelector("#main");
          const heading = main.querySelector(".page-heading");
          const card = main.querySelector(".card");
          const edge = main.getBoundingClientRect().left + parseFloat(getComputedStyle(main).paddingLeft);
          return {
            edge, title: heading.getBoundingClientRect().left,
            card: card.getBoundingClientRect().left, cardWidth: card.getBoundingClientRect().width,
            formWidth: main.querySelector(".mw-form")?.getBoundingClientRect().width,
            cardFormWidth: main.querySelector("[data-card-layout]")?.getBoundingClientRect().width,
            cardOwnerWidth: main.querySelector("[data-card-layout]")?.parentElement.getBoundingClientRect().width
          };
        });
        assert.ok(Math.abs(layout.edge-layout.title) <= 1, name + " header " + JSON.stringify(layout));
        assert.ok(Math.abs(layout.edge-layout.card) <= 1, name + " card " + JSON.stringify(layout));
        if (name === "picker") assert.ok(layout.formWidth > 0 && layout.formWidth <= 901);
        if (["new-work", "new-document"].includes(name)) {
          const category = await page.locator("#id_direction_leaf").evaluate(element => ({
            required: element.tomselect.focus_node.getAttribute("aria-required"),
            name: document.getElementById(element.tomselect.focus_node.getAttribute("aria-labelledby"))?.textContent,
            query: element.tomselect.control_input.getAttribute("aria-label")
          }));
          assert.equal(category.required, "true");
          assert.match(category.name, /Категория/);
          assert.match(category.query, /Категория/);
          const actions = page.locator("form.card > .card-footer");
          const lastAction = actions.locator("a, button").last();
          assert.equal(await lastAction.getAttribute("type"), "submit");
          assert.equal(await actions.locator("[data-save]").count(), 1);
          await checkBadgeContrast(actions.locator("[data-save]"), name + " primary action");
          const groups = page.locator("form.card fieldset[data-card-group]");
          const names = await groups.evaluateAll(nodes => nodes.map(node => node.dataset.cardGroup));
          assert.deepEqual(names, name === "new-work"
            ? ["classification", "scope", "period", "objects", "execution", "details"].filter(group => group !== "objects" || names.includes("objects"))
            : ["document", "classification", "scope", "period", "objects", "details"].filter(group => group !== "objects" || names.includes("objects")));
          assert.equal(await page.locator('fieldset[data-card-group="classification"] #id_direction').count(), 1);
          assert.equal(await page.locator('fieldset[data-card-group="period"] #id_period_start').count(), 1);
          if (name === "new-work") {
            assert.equal(await page.locator('fieldset[data-card-group="execution"] [name="due_date"]').count(), 1);
            assert.equal(await page.locator('fieldset[data-card-group="details"] [name="description"]').count(), 1);
          }
          const footer = await actions.evaluate(element => ({
            position: getComputedStyle(element).position,
            bottom: element.getBoundingClientRect().bottom,
            height: innerHeight
          }));
          assert.equal(footer.position, "sticky");
          assert.ok(footer.bottom <= footer.height + 1, `Form actions outside viewport: ${name} ${width}`);
          const fraction = width >= 1400 ? 9 / 12 : width >= 1200 ? 10 / 12 : 1;
          assert.ok(layout.cardFormWidth > 0 && Math.abs(layout.cardFormWidth - layout.cardOwnerWidth * fraction) <= 1,
            name + " responsive card grid " + JSON.stringify(layout));
          assert.ok(Math.abs(layout.cardWidth-layout.cardFormWidth) <= 1, name + " card fills grid");
        }
        const dimensions = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
        assert.ok(dimensions[0] <= dimensions[1] + 1, `${name} ${width}: ${dimensions}`);
        if (["works", "documents", "card", "control", "new-work", "new-document"].includes(name)) {
          await designGeometry(page, name, designResults);
        }
        await page.screenshot({path:path.join(evidence, `${name}-${width}.png`)});
      }
      console.log(`PASS 8 screens at ${width}×${height}`);
    }

    assert.equal(designResults.length, 24);
    fs.writeFileSync(path.join(evidence, "design-geometry.json"), JSON.stringify(designResults, null, 2));
    // Тот же пустой результат, измеренный в HTML-референсе, не растягивает
    // карточку на весь экран. Проверяем отдельное состояние реестра.
    await go("/works/?scope=all&q=NF-no-such-work-visual-check");
    assert.equal(await page.locator("#work-results table").count(), 0);
    const empty = await page.locator("#work-results").evaluate(root => {
      const height = selector => root.querySelector(selector).getBoundingClientRect().height;
      return {
        card: height(".card"), pane: height(".registry-table"),
        button: height(".registry-table .btn"), footer: height("footer"),
      };
    });
    for (const [key, value] of Object.entries({
      card: 408.59375, pane: 195.15625, button: 38.65625, footer: 49,
    })) {
      assert.ok(Math.abs(empty[key] - value) <= 1.1,
        `empty works ${key}: ${empty[key]} vs ${value}`);
    }
    await page.screenshot({path:path.join(evidence, "works-empty-1920.png")});
    console.log("PASS empty works reference geometry");
    await go("/control/?direction=" + seed.direction);
    await checkCharts();
    const filteredDirections = await page.locator("[data-direction-id]").evaluateAll(items => items.map(item => Number(item.dataset.directionId)));
    assert.deepEqual(filteredDirections, [seed.direction]);
    await go("/control/?direction=invalid");
    assert.equal(await page.locator("#control-trend").count(), 0);
    console.log("PASS local Chart.js, dataset parity, four viewports, filtered and invalid control");

    // Штатные ссылки querystring Django и фрагменты HTMX сохраняют область и поиск.
    await go("/works/?scope=mine&status=open&q=Путевые");
    const allLink = page.getByRole("navigation", {name:"Область работ"}).getByRole("link", {name:"Все работы", exact:true});
    const scopeResponse = page.waitForResponse(r => r.url().includes("scope=all") && r.request().headers()["hx-request"] === "true");
    await allLink.focus();
    await page.keyboard.press("Enter");
    assert.equal((await scopeResponse).status(), 200);
    await page.waitForFunction(() => new URL(location.href).searchParams.get("scope")==="all");
    assert.equal(new URL(page.url()).searchParams.get("q"), "Путевые");
    await page.waitForFunction(() => document.activeElement?.dataset.registryNav === "scope-all");
    assert.equal(await page.locator(".app-navbar").count(), 1);
    await page.getByRole("navigation",{name:"Быстрые фильтры"}).getByRole("link",{name:"Ожидают ответа",exact:true}).click();
    await page.waitForFunction(() => new URL(location.href).searchParams.get("focus")==="waiting");
    assert.equal(new URL(page.url()).searchParams.get("scope"),"all");
    assert.equal(new URL(page.url()).searchParams.get("q"),"Путевые");
    const iconResponse = await page.request.get(root+"/static/veqta/vendor/lucide/0.456.0/icons.svg");
    assert.equal(iconResponse.status(),200);
    assert.match(await iconResponse.text(), /id="clipboard-list"/);
    await go(`/works/${seed.work}/`);
    await page.locator("button[aria-label='Дополнительные действия']").click();
    assert.ok(await page.getByRole("link",{name:"Изменить сведения"}).isVisible());
    await page.locator("button[aria-label='Дополнительные действия']").click();
    assert.equal(await page.getByRole("link",{name:"Изменить сведения"}).isVisible(),false);
    console.log("PASS one-click scope and focus, URL preservation, local Lucide sprite and native context menu");

    await go("/documents/");
    const firstPageName = await page.locator("#document-results tbody tr").first().textContent();
    const nextResponse = page.waitForResponse(r => r.url().includes("/documents/?page=2") && r.request().headers()["hx-request"] === "true");
    await page.getByRole("link",{name:"Далее", exact:true}).focus();
    await page.keyboard.press("Enter");
    assert.equal((await nextResponse).status(),200);
    await page.waitForFunction(first => document.querySelector("#document-results tbody tr").textContent !== first, firstPageName);
    assert.equal(await page.locator(".app-navbar").count(),1);
    assert.match(page.url(), /page=2/);
    await page.waitForFunction(() => document.activeElement?.matches("#document-results .registry-table"));
    await page.goBack();
    await page.waitForFunction(first => document.querySelector("#document-results tbody tr")?.textContent === first, firstPageName);
    assert.equal(await page.locator(".app-navbar").count(),1);
    await page.goForward();
    await page.waitForFunction(first => new URL(location.href).searchParams.get("page") === "2" && document.querySelector("#document-results tbody tr")?.textContent !== first, firstPageName);
    assert.equal(await page.locator(".app-navbar").count(), 1);
    console.log("PASS H05 browser forward");
    console.log("PASS HTMX pagination and browser back");

    for (const [url, label, id, results] of [
      ["/works/?scope=all", "Работа", seed.work, "#work-results"],
      ["/documents/", "Документ", seed.old, "#document-results"],
    ]) {
      await go(url);
      const query = label+" № "+id;
      await page.locator("#id_q").fill(query);
      await page.waitForFunction(({query, results}) =>
        new URL(location.href).searchParams.get("q") === query &&
        document.querySelectorAll(results+" tbody tr").length === 1 &&
        document.querySelector(results+" tbody").textContent.includes(query),
        {query, results});
      await page.screenshot({path:path.join(evidence,"a09-"+(label==="Работа"?"work":"document")+"-search.png")});
    }
    console.log("PASS A09 exact numbered registry searches over HTMX");
    await go("/documents/");
    await page.locator("#id_q").fill("CI-000");
    const fragmentResponse = page.waitForResponse(r => r.url().includes("/documents/?") && r.request().headers()["hx-request"] === "true");
    assert.equal((await fragmentResponse).status(),200);
    await page.waitForFunction(() => document.querySelectorAll("#document-results tbody tr").length === 1 && document.querySelector("#document-results tbody").textContent.includes("CI-000"));
    assert.equal(await page.locator(".app-navbar").count(),1);
    console.log("PASS native HTMX registry filtering");

    // F01: работы и документы используют общие элементы реестра без дублирования полей.
    for (const [url, panelId, primaryName] of [
      ["/works/?scope=all", "work-filters", "status"],
      ["/documents/", "document-filters", "document_kind"],
    ]) {
      await go(url);
      const filterForm = page.locator("form.filter-panel");
      assert.equal(await filterForm.locator('[name="q"]').count(), 1);
      assert.equal(await filterForm.locator('[name="sort"]').count(), 1);
      assert.equal(await filterForm.locator(`[name="${primaryName}"]`).count(), 1);
      const toggle = filterForm.getByRole("button", {name:"Фильтры"});
      assert.equal(await toggle.getAttribute("aria-controls"), panelId);
      assert.equal(await toggle.getAttribute("aria-expanded"), "false");
      await toggle.click();
      const panel = page.locator("#" + panelId);
      await panel.waitFor({state:"visible"});
      assert.equal(await toggle.getAttribute("aria-expanded"), "true");
      assert.ok(await panel.getByRole("button", {name:"Применить"}).isVisible());
      await page.locator("#id_q").fill("F01-empty-search-987654321");
      await page.getByText("Ничего не найдено", {exact:true}).waitFor();
      assert.ok(await page.getByText("Измените условия поиска.", {exact:true}).isVisible());
      await page.waitForFunction(() => document.activeElement?.id === "id_q" && document.querySelector("[data-registry-filter-toggle]")?.getAttribute("aria-expanded") === "true");
      assert.ok(await panel.isVisible());
      await Promise.all([page.waitForNavigation(), page.getByRole("link", {name:"Сбросить фильтры", exact:true}).click()]);
      assert.equal(new URL(page.url()).searchParams.has("q"), false);
    }
    console.log("PASS F01 shared filters, empty state and reset in both registries");

    // F05: ошибка GET реестра сохраняет предыдущий список и введённый запрос.
    await go("/documents/");
    const previousRows = await page.locator("#document-results tbody").innerText();
    const previousUrl = page.url();
    const registryFailure = /\/documents\/\?[^#]*q=F05-transport-failure/;
    const rejectRegistry = route => route.fulfill({status:503, contentType:"text/html", body:"Unavailable"});
    await page.route(registryFailure, rejectRegistry);
    await page.locator("#id_q").fill("F05-transport-failure");
    await page.locator("[data-registry-error]").waitFor();
    assert.equal(await page.locator("#document-results tbody").innerText(), previousRows);
    assert.equal(await page.locator("#id_q").inputValue(), "F05-transport-failure");
    await page.waitForFunction(() => !document.querySelector("#document-results-loading")?.classList.contains("htmx-request"));
    assert.equal(page.url(), previousUrl);
    await page.unroute(registryFailure, rejectRegistry);
    await page.locator("#id_q").fill("CI-000");
    await page.waitForFunction(() => !document.querySelector("[data-registry-error]") && document.querySelectorAll("#document-results tbody tr").length === 1 && document.querySelector("#document-results tbody")?.textContent.includes("CI-000"));
    console.log("PASS F05 registry error recovery, filter disclosure and focus");

    // H04/H06: failures and empty responses preserve committed URL, history and rows,
    // including response-header overrides; a subsequent successful search recovers.
    for (const [url, results] of [["/works/?scope=all", "#work-results"], ["/documents/", "#document-results"]]) {
      for (const [mode, header] of [[403,"HX-Push-Url"], [409,"HX-Replace-Url"], [503,"HX-Push-Url"], [204,"HX-Replace-Url"], ["network",null]]) {
        await go(url);
        const beforeUrl = page.url();
        const beforeHistory = await page.evaluate(() => history.length);
        const beforeRows = await page.locator(results + " tbody").innerText();
        const query = "H04-H06-failure";
        const pattern = /[?&]q=H04-H06-failure(?:&|$)/;
        const fail = route => mode === "network" ? route.abort("failed") :
          route.fulfill({status:mode, ...(mode === 204 ? {} : {body:"Synthetic failure"}), headers:{[header]:"/unexpected/"}});
        await page.route(pattern, fail);
        try {
          await page.evaluate(() => {
            window.__n06TransportDone = false;
            document.addEventListener("htmx:finally:request", () => { window.__n06TransportDone = true; }, {once:true});
          });
          await page.locator("#id_q").fill(query);
          await page.waitForFunction(() => window.__n06TransportDone);
          if (mode === 204) assert.equal(await page.locator("[data-registry-error]").count(), 0);
          else await page.locator("[data-registry-error]").waitFor();
          assert.equal(page.url(), beforeUrl);
          assert.equal(await page.evaluate(() => history.length), beforeHistory);
          assert.equal(await page.locator(results + " tbody").innerText(), beforeRows);
          assert.equal(await page.locator("#id_q").inputValue(), query);
        } finally {
          await page.unroute(pattern, fail);
        }
        await page.locator("#id_q").fill("H06-recovery-no-results");
        await page.waitForFunction(() => new URL(location.href).searchParams.get("q") === "H06-recovery-no-results" && !document.querySelector("[data-registry-error]"));
        console.log("PASS H04/H06 registry failure and recovery:", url, mode);
      }
    }

    // H01/H02/H03: hold the older search response until a newer request wins.
    for (const [url, results, navigation] of [
      ["/works/?scope=all", "#work-results", "search"],
      ["/documents/", "#document-results", "search"],
      ["/documents/", "#document-results", "page"],
      ["/works/?scope=all", "#work-results", "quick"],
    ]) {
      await go(url);
      const oldQuery = "H01-obsolete-search";
      let release;
      const gate = new Promise(resolve => { release = resolve; });
      let arrived;
      const intercepted = new Promise(resolve => { arrived = resolve; });
      const pattern = /[?&]q=H01-obsolete-search(?:&|$)/;
      const hold = async route => {
        arrived();
        await gate;
        // The browser may have cancelled this request via hx-sync.
        await route.continue().catch(() => {});
      };
      await page.route(pattern, hold);
      try {
        await page.locator("#id_q").fill(oldQuery);
        await Promise.race([intercepted, new Promise((_, reject) =>
          setTimeout(() => reject(new Error("H01 search not intercepted")), 10000))]);
        // URL history is updated before the HTMX swap/settle lifecycle completes.
        // Observe the winning registry node only after its inserted content is settled.
        await page.evaluate(selector => {
          window.__n06WinningRegistry = null;
          document.addEventListener("htmx:after:settle", event => {
            const node = (event.detail.newContent || []).find(item => item.matches?.(selector));
            if (node) window.__n06WinningRegistry = node;
          });
        }, results);
        if (navigation === "search") {
          await page.locator("#id_q").fill("H01-current-search");
          await page.waitForFunction(() => new URL(location.href).searchParams.get("q") === "H01-current-search");
        } else if (navigation === "page") {
          await page.getByRole("link", {name:"Далее", exact:true}).click();
          await page.waitForFunction(() => new URL(location.href).searchParams.get("page") === "2");
        } else {
          await page.getByRole("navigation",{name:"Быстрые фильтры"}).getByRole("link",{name:"Ожидают ответа",exact:true}).click();
          await page.waitForFunction(() => new URL(location.href).searchParams.get("focus") === "waiting");
        }
        await page.waitForFunction(selector => window.__n06WinningRegistry === document.querySelector(selector), results);
        const winningUrl = page.url();
        const surface = page.locator(results + " .registry-table");
        const winningRows = await surface.innerText();
        const winningQuery = await page.locator("#id_q").inputValue();
        await page.evaluate(selector => { window.__n06CommittedNode = document.querySelector(selector); }, results);
        release();
        await page.unroute(pattern, hold);
        await page.waitForTimeout(600);
        assert.equal(page.url(), winningUrl);
        assert.equal(await surface.innerText(), winningRows);
        assert.equal(await page.locator("#id_q").inputValue(), winningQuery);
        assert.equal(await page.locator(results).count(), 1);
        assert.ok(await page.evaluate(selector => window.__n06CommittedNode === document.querySelector(selector), results));
        console.log("PASS H01-H03 registry latest request wins:", url, navigation);
      } finally {
        release();
        await page.unroute(pattern, hold);
      }
    }

    const picker = `/works/${seed.work}/attach/basis/existing/`;
    await go(picker);
    assert.ok(await page.locator("#id_document option").count() <= 26);
    await page.locator("[name=document_q]").fill("Документ № "+seed.old);
    await page.waitForFunction(() => document.querySelectorAll("#id_document option").length === 2);
    await page.locator("#id_document").selectOption(String(seed.old));
    await submit(page.getByRole("button", {name:"Сохранить"}));
    assert.ok(page.url().includes(`/works/${seed.work}/`));
    assert.ok(await page.getByText("Документ № "+seed.old+" · Служебная записка № CI-000",{exact:true}).first().isVisible());
    console.log("PASS search, select and attach from archive");

    await go(`/works/${seed.work}/note/`);
    await page.locator("#id_text").fill("Browser note: preserve input");
    await page.getByRole("button",{name:"Выбрать из архива"}).click();
    await page.locator("input[name=documents][value=\""+seed.latest+"\"]").check();
    await page.locator("[name=documents_q]").fill("CI-000");
    await page.locator("input[name=documents][value=\""+seed.old+"\"]").waitFor();
    assert.equal(await page.locator("#id_text").inputValue(),"Browser note: preserve input");
    assert.ok(await page.locator("input[name=documents][value=\""+seed.latest+"\"]").isChecked());
    assert.equal(await page.locator("[data-picker-count]").textContent(),"Выбрано: 1");
    await page.locator("input[name=documents][value=\""+seed.old+"\"]").check();
    await submit(page.getByRole("button",{name:"Сохранить"}));
    assert.ok(await page.getByText("Browser note: preserve input",{exact:true}).isVisible());
    console.log("PASS multi-document selection and unsaved form data survive search");

    // Два независимых поля подбора в одной форме: поиск фрагмента не сбрасывает соседнее поле.
    await go("/works/done/");
    await page.locator("button[data-bs-target='#id_basis_archive']").click();
    await page.locator("#id_basis").selectOption(String(seed.latest));
    await page.locator("button[data-bs-target='#id_result_documents_archive']").click();
    await page.locator(`input[name=result_documents][value="${seed.latest}"]`).check();
    await page.locator("#id_result").fill("R02 two-picker draft");
    await page.evaluate(() => { window._r02Basis = document.getElementById("id_basis_choices"); });
    const targetSearch = page.waitForResponse(r => r.url().includes("_picker=result_documents") && r.request().headers()["hx-request"] === "true");
    await page.locator("[name=result_documents_q]").fill("CI-000");
    assert.equal((await targetSearch).status(), 200);
    await page.locator(`input[name=result_documents][value="${seed.old}"]`).waitFor();
    assert.equal(await page.locator("#id_basis").inputValue(), String(seed.latest));
    assert.ok(await page.evaluate(() => window._r02Basis === document.getElementById("id_basis_choices")));
    assert.ok(await page.locator(`input[name=result_documents][value="${seed.latest}"]`).isChecked());
    assert.equal(await page.locator("#id_result").inputValue(), "R02 two-picker draft");
    console.log("PASS targeted two-picker HTMX search preserves peer selection, node and draft");

    await page.setViewportSize({width:1440,height:900});
    await go("/works/new/");
    const orgs = page.locator("#id_organizations + .ts-wrapper");
    await orgs.locator(".ts-control").click();
    const options = orgs.locator(".ts-dropdown [data-selectable]").filter({hasText: /Организация [АБВ]/});
    await options.nth(1).waitFor({state:"visible"});
    const ids = await options.evaluateAll(rows=>rows.slice(0,2).map(row=>row.dataset.value));
    await options.nth(0).click();
    await page.waitForFunction(() => {
      const select = document.querySelector("#id_departments");
      const options = Object.values(select.tomselect.options);
      return options.filter(option => !option.disabled).length === 1;
    });
    await options.nth(1).click();
    await page.waitForFunction(() => {
      const select = document.querySelector("#id_departments");
      return Object.values(select.tomselect.options).filter(option => !option.disabled).length === 2;
    });
    assert.deepEqual(await page.locator("#id_organizations").evaluate(el=>[...el.selectedOptions].map(o=>o.value).sort()),ids.slice().sort());
    await page.waitForFunction(()=>document.querySelectorAll("#id_organizations + .ts-wrapper .ts-dropdown input[type=checkbox]:checked").length===2);
    await page.screenshot({path:path.join(evidence,"catalog-dropdown-1440.png"),animations:"disabled"});
    await page.keyboard.press("Escape");
    await options.nth(0).waitFor({state:"hidden"});
    await orgs.locator(".item .remove").first().click();
    assert.equal(await page.locator("#id_organizations option:checked").count(),1);
    await orgs.locator(".clear-button").focus();
    await page.keyboard.press("Enter");
    assert.equal(await page.locator("#id_organizations option:checked").count(),0);
    if (!await options.nth(0).isVisible()) await orgs.locator(".ts-control").click();
    await options.nth(0).click();
    await options.nth(1).click();
    await page.keyboard.press("Escape");
    // Tom Select меняет исходный select; Django получает те же первичные ключи.
    const single = page.locator("#id_direction_leaf + .ts-wrapper");
    await single.locator(".ts-control").click();
    await single.locator(".dropdown-input").fill("МАЙ");
    await page.waitForFunction(() => {
      const rows = document.querySelectorAll("#id_direction_leaf + .ts-wrapper .ts-dropdown [data-selectable]");
      return rows.length === 1 && rows[0].textContent.includes("Май — контроль");
    });
    await single.locator(".dropdown-input").fill("Исправление");
    await page.waitForFunction(()=>document.querySelectorAll("#id_direction_leaf + .ts-wrapper .ts-dropdown [data-selectable]").length===1);
    await single.locator(".ts-dropdown [data-selectable]").filter({hasText:"Исправление"}).click();
    assert.equal(await page.locator("#id_operation_kind").inputValue(),String(seed.operation));
    assert.equal(await page.locator("#id_direction").inputValue(),String(seed.direction));
    await page.getByRole("button",{name:"Прошлый месяц",exact:true}).click();
    assert.match(await page.locator("#id_period_start").inputValue(), /^\d{4}-\d{2}-01$/);
    await page.waitForFunction(()=>document.querySelector("#name-preview")?.textContent.includes("Исправление Путевые листы"));
    assert.match(await page.locator("#name-preview").innerText(),/Организация/);
    await page.screenshot({path:path.join(evidence,"name-preview-1440.png"),animations:"disabled"});
    await single.locator(".ts-control").click();
    await single.locator(".dropdown-input").fill("Сог");
    await single.locator(".ts-dropdown [data-selectable]").filter({hasText:"Сог"}).waitFor();
    await page.screenshot({path:path.join(evidence,"single-search-1440.png"),animations:"disabled"});
    await single.locator(".dropdown-input").fill("несуществующий вариант");
    await single.getByText("Ничего не найдено",{exact:true}).waitFor();
    await page.keyboard.press("Escape");
    await page.getByRole("button",{name:"Очистить",exact:true}).click();
    assert.equal(await page.locator("#id_period_end").inputValue(),"");
    console.log("PASS searchable single catalog, preset dates and shared name preview");

    await go("/works/?scope=all");
    await page.getByText("Фильтры",{exact:true}).click();
    await page.evaluate(()=>window._previousSelect=document.querySelector("#id_operation_kind"));
    const filterPicker = page.locator("#id_operation_kind + .ts-wrapper");
    await filterPicker.locator(".ts-control").click();
    await filterPicker.locator(".dropdown-input").fill("Исправление");
    await filterPicker.locator(".ts-dropdown [data-selectable]").filter({hasText:"Исправление"}).click();
    await page.waitForFunction(value=>new URL(location.href).searchParams.get("operation_kind")===value && !window._previousSelect.tomselect && document.querySelector("#id_operation_kind")!==window._previousSelect && !!document.querySelector("#id_operation_kind")?.tomselect,String(seed.operation));
    assert.equal(await filterPicker.count(),1);
    assert.equal(await page.locator("#id_operation_kind").inputValue(),String(seed.operation));
    console.log("PASS Tom Select filter survives HTMX replacement without stale instance");

    await go("/works/?scope=all&q=Путевые");
    await page.locator("#id_sort").selectOption("old");
    await page.waitForFunction(()=>new URL(location.href).searchParams.get("sort")==="old");
    assert.equal(new URL(page.url()).searchParams.get("q"),"Путевые");
    const origin = page.url();
    await page.locator("#work-results").getByRole("link",{name:"Исправление · Путевые листы"}).first().click();
    await page.locator("#work-card").getByRole("link",{name:"CI-001"}).first().click();
    await page.getByRole("link",{name:"Работы",exact:true}).last().click();
    assert.equal(page.url(),origin);
    console.log("PASS sorting and cross-registry origin preservation");
    await go(`/works/${seed.work}/`);
    const urlBefore = page.url();
    const panel = page.locator("#action-panel");
    const opened = async () => {
      await page.waitForFunction(() => {
        const p = document.querySelector("#action-panel");
        const rect = p.getBoundingClientRect();
        return p.classList.contains("show") && !p.classList.contains("showing") && rect.right <= innerWidth+1 && rect.left >= 0 && rect.width >= 500;
      });
    };
    await page.getByRole("link",{name:"Записать действие"}).click();
    await opened();
    const actionTitle = (await panel.locator("h2").innerText()).trim();
    assert.ok(await page.getByRole("dialog",{name:actionTitle,exact:true}).isVisible());
    await page.keyboard.press("Escape");
    await panel.waitFor({state:"hidden"});
    await page.waitForFunction(() => document.activeElement?.textContent.trim() === "Записать действие");
    await page.getByRole("link",{name:"Записать действие"}).click();
    await opened();
    // Нативный Offcanvas обеспечивает прокрутку обеих осей без переопределения темы.
    assert.deepEqual(await panel.locator(".offcanvas-body").evaluate(element => {
      const style = getComputedStyle(element);
      return [style.overflowX, style.overflowY];
    }), ["auto", "auto"]);
    assert.equal(await panel.locator(".optional-archive").isVisible(),false);
    // Имитируем сбой передачи без сохранения предметного действия.
    const notePattern = "**/works/"+seed.work+"/note/**";
    await panel.locator("#id_text").fill("Текст сохраняется при сбое");
    const failed = async route => route.request().method()==="POST" ? route.fulfill({status:503,body:"Synthetic 503"}) : route.continue();
    await page.route(notePattern,failed);
    await panel.getByRole("button",{name:"Сохранить"}).click();
    await panel.getByText("Действие не подтверждено. Код 503.",{exact:false}).waitFor();
    assert.equal(await panel.locator("#id_text").inputValue(),"Текст сохраняется при сбое");
    await page.unroute(notePattern,failed);
    const broken = async route => route.request().method()==="POST" ? route.abort("failed") : route.continue();
    await page.route(notePattern,broken);
    await panel.getByRole("button",{name:"Сохранить"}).click();
    await panel.getByText("Соединение прервано.",{exact:false}).waitFor();
    assert.equal(await panel.locator("#id_text").inputValue(),"Текст сохраняется при сбое");
    await page.screenshot({path:path.join(evidence,"transport-error-1440.png"),animations:"disabled"});
    await page.unroute(notePattern,broken);
    console.log("PASS 503 and network interruption preserve form without automatic retry");
    await panel.locator("#id_text").fill("UI03 inline note");
    await page.screenshot({path:path.join(evidence,"action-panel-1440.png"),animations:"disabled"});
    let h08Posts = 0;
    let h12Refreshes = 0;
    const countSave = request => {
      const pathname = new URL(request.url()).pathname;
      if (request.method() === "POST" && pathname === "/works/" + seed.work + "/note/") h08Posts++;
      if (request.method() === "GET" && pathname === "/works/" + seed.work + "/" && request.headers()["hx-request"] === "true") h12Refreshes++;
    };
    page.on("request", countSave);
    await panel.getByRole("button",{name:"Сохранить"}).evaluate(button => {
      button.click();
      button.click();
    });
    await page.getByText("UI03 inline note",{exact:true}).waitFor();
    assert.equal(h08Posts, 1);
    assert.equal(h12Refreshes, 1);
    assert.equal(await page.getByText("UI03 inline note",{exact:true}).count(), 1);
    page.off("request", countSave);
    console.log("PASS H08/H12 double activation, one POST and one card refresh");
    assert.equal(page.url(),urlBefore);
    await panel.waitFor({state:"hidden"});

    // Подтверждённый POST не повторяется после сбоя обновления карточки.
    for (const mode of ["http", "network"]) {
      await page.getByRole("link",{name:"Записать действие"}).click();
      await opened();
      const note = "Проверка сохранения перед ошибкой обновления " + mode;
      await panel.locator("#id_text").fill(note);
      let posts = 0;
      const countPost = request => {
        if (request.method() === "POST" && request.url().includes("/note/")) posts++;
      };
      page.on("request", countPost);
      let failedRefreshes = 0;
      const failRefresh = async route => {
        if (route.request().method() !== "GET" || new URL(route.request().url()).pathname !== "/works/" + seed.work + "/") return route.continue();
        assert.match(route.request().headers()["hx-target"] || "", /#work-card$/);
        failedRefreshes++;
        return mode === "http" ? route.fulfill({status:503,body:"Synthetic refresh failure"}) : route.abort("failed");
      };
      const cardPattern = "**/works/" + seed.work + "/**";
      await page.route(cardPattern, failRefresh);
      await panel.getByRole("button",{name:"Сохранить"}).click();
      const warning = page.locator("[data-refresh-error]");
      await warning.waitFor();
      await panel.waitFor({state:"hidden"});
      assert.match(await warning.innerText(), /Действие сохранено/);
      assert.equal(await page.getByText(note,{exact:true}).count(),0);
      if (mode === "http") await page.screenshot({path:path.join(evidence,"saved-refresh-error.png")});
      await page.unroute(cardPattern,failRefresh);
      await Promise.all([page.waitForNavigation(),warning.getByRole("link",{name:"Обновить карточку"}).click()]);
      await page.getByText(note,{exact:true}).waitFor();
      assert.equal(await page.getByText(note,{exact:true}).count(),1);
      assert.equal(posts,1);
      assert.equal(failedRefreshes,1);
      page.off("request",countPost);
    }
    console.log("PASS acknowledged save, HTTP/network refresh failures, reload GET and no duplicate POST");

    await page.getByRole("link",{name:"Зафиксировать ответ"}).click();
    await opened();
    assert.ok(await panel.getByText("Подтверждение исправлений в 1С",{exact:true}).isVisible());
    assert.match(await panel.innerText(), /Бухгалтерия/);
    await page.screenshot({path:path.join(evidence,"request-answer-1440.png"),animations:"disabled"});
    await panel.getByRole("button",{name:"Отмена"}).click();
    await panel.waitFor({state:"hidden"});

    await page.getByRole("button",{name:"Дополнительные действия",exact:true}).click();
    await page.getByRole("link",{name:"Отменить работу",exact:true}).click();
    const modal = page.locator("#action-modal");
    await page.waitForFunction(() => document.querySelector("#action-modal").classList.contains("show") && document.querySelector("#action-modal").getBoundingClientRect().width > 0);
    await modal.locator("#id_text").fill("Конфликт версии для CI");
    // Устаревший anchor: сервер должен отклонить изменение.
    await modal.locator("#id_anchor").evaluate(e=>e.value="-1");
    await page.screenshot({path:path.join(evidence,"confirm-modal-1440.png"),animations:"disabled"});
    await modal.getByRole("button",{name:"Отменить работу",exact:true}).click();
    await modal.getByText("Действие не выполнено",{exact:true}).waitFor();
    assert.ok(await page.getByRole("dialog",{name:"Действие не выполнено",exact:true}).isVisible());
    await page.waitForFunction(() => document.activeElement?.id === "action-modal-title");
    await modal.getByRole("button",{name:"Закрыть"}).click();
    await modal.waitFor({state:"hidden"});
    await page.waitForFunction(() => document.activeElement?.getAttribute("aria-label") === "Дополнительные действия");
    console.log("PASS F06 dialog titles and focus return including dropdown actions");
    assert.equal(page.url(),urlBefore);
    assert.ok(await page.getByText("Открыта · Ожидает ответ",{exact:true}).isVisible());

    // R02-08: boosted attachment form only; purpose selection is not a request.
    await page.getByRole("link",{name:"Из архива",exact:true}).click();
    await opened();
    assert.equal(await panel.locator("form").getAttribute("hx-boost"),"true");
    assert.equal(await panel.locator("form").getAttribute("hx-post"),null);
    await panel.locator("#id_document").selectOption(String(seed.latest));
    let purposeRequests = 0;
    const countPurpose = request => {
      if (/\/attach\/(basis|material)\/(existing|new)\/$/.test(new URL(request.url()).pathname) &&
          !new URL(request.url()).searchParams.has("_picker") &&
          !new URL(request.url()).searchParams.has("_preview")) purposeRequests++;
    };
    page.on("request",countPurpose);
    for (const [label,purpose] of [["Основание","basis"],["Материал","material"]]) {
      await panel.getByRole("link",{name:label,exact:true}).click();
      assert.ok(new URL(await panel.locator("form").getAttribute("action"),root).pathname.endsWith("/attach/"+purpose+"/existing/"));
      assert.equal(await panel.locator("#id_document").inputValue(),String(seed.latest));
      assert.equal(await panel.getByRole("link",{name:label,exact:true}).getAttribute("aria-current"),"true");
    }
    assert.equal(purposeRequests,0);
    page.off("request",countPurpose);
    await panel.getByRole("button",{name:"Отмена"}).click();
    await panel.waitFor({state:"hidden"});

    await page.getByRole("link",{name:"Загрузить файл"}).click();
    await opened();
    assert.equal(await panel.locator("form").getAttribute("hx-boost"),"true");
    assert.equal(await panel.locator("form").getAttribute("hx-post"),null);
    assert.ok(await panel.locator("#id_file").isVisible());
    await selectCatalog(panel,"#id_document_kind",seed.kind);
    await panel.locator("#id_context_note").fill("CI-UI03-INLINE-FILE");
    await panel.locator("#id_file").setInputFiles({name:"ci-inline-original.txt",mimeType:"text/plain",buffer:original});
    purposeRequests = 0;
    page.on("request",countPurpose);
    for (const [label,purpose] of [["Основание","basis"],["Материал","material"],["Основание","basis"]]) {
      await panel.getByRole("link",{name:label,exact:true}).click();
      assert.ok(new URL(await panel.locator("form").getAttribute("action"),root).pathname.endsWith("/attach/"+purpose+"/new/"));
      assert.equal(await panel.locator("#id_context_note").inputValue(),"CI-UI03-INLINE-FILE");
      assert.equal(await panel.locator("#id_file").evaluate(e=>e.files.length),1);
      assert.equal(await panel.getByRole("link",{name:label,exact:true}).getAttribute("aria-current"),"true");
    }
    assert.equal(purposeRequests,0);
    await page.screenshot({path:path.join(evidence,"attachment-upload-1440.png"),animations:"disabled"});
    const attachPost = page.waitForRequest(r => r.method() === "POST" && new URL(r.url()).pathname.endsWith("/attach/basis/new/"));
    await panel.getByRole("button",{name:"Сохранить"}).evaluate(button => { button.click(); button.click(); });
    const attachmentRequest = await attachPost;
    assert.equal(attachmentRequest.headers()["hx-request"],"true");
    assert.match(attachmentRequest.headers()["content-type"],/multipart\/form-data/);
    await page.locator("#work-card").getByRole("link",{name:/ci-inline-original\.txt/}).first().waitFor();
    assert.equal(purposeRequests,1);
    page.off("request",countPurpose);
    console.log("PASS R02-08 native scoped boost, both purpose switches, retained archive/file and exactly one multipart POST");
    await panel.waitFor({state:"hidden"});
    assert.equal(page.url(),urlBefore);
    const attachedRow=page.locator("#work-card").getByRole("link",{name:/ci-inline-original\.txt/}).first().locator("..");
    assert.match(await attachedRow.innerText(),/Основание/);
    console.log("PASS Bootstrap dropdown, in-place note, request context, modal conflict, purpose change preserves file, direct contextual upload");

    await page.getByRole("link",{name:"Записать действие"}).click();
    await opened();
    await panel.locator("#id_text").fill("UI05: документ в составе действия");
    await panel.getByRole("button",{name:"Загрузить файл"}).click();
    await panel.locator(".context-original.collapse.show").waitFor();
    await selectCatalog(panel,"#id_new_documents-document_kind",seed.kind);
    await panel.locator("#id_new_documents-context_note").fill("CI-UI05-NOTE");
    const png = fs.readFileSync(path.join(__dirname,"fixtures","context-original.png"));
    await panel.locator("#id_new_documents-file").setInputFiles({name:"ci-context.png",mimeType:"image/png",buffer:png});
    await panel.getByRole("button",{name:"Загрузить файл"}).click();
    await panel.locator(".context-original").waitFor({state:"hidden"});
    assert.match(await panel.locator("[data-upload-summary]").innerText(),/ci-context.png/);
    await page.screenshot({path:path.join(evidence,"hidden-upload-draft.png")});
    await panel.getByRole("button",{name:"Загрузить файл"}).click();
    await panel.locator(".context-original.collapse.show").waitFor();
    await panel.getByRole("button",{name:"Убрать документ"}).click();
    await panel.locator(".context-original").waitFor({state:"hidden"});
    assert.equal(await panel.locator("#id_new_documents-file").evaluate(e=>e.files.length),0);
    assert.equal(await panel.locator("#id_new_documents-document_kind").inputValue(),"");
    assert.equal(await panel.locator("#id_new_documents-context_note").inputValue(),"");
    assert.equal(await panel.locator("[data-upload-summary]").innerText(),"");
    await panel.locator("#id_text").fill("Документ убран, записано только примечание");
    await panel.getByRole("button",{name:"Сохранить"}).click();
    await page.getByText("Документ убран, записано только примечание",{exact:true}).waitFor();
    await panel.waitFor({state:"hidden"});
    assert.equal(await page.locator("#work-card").getByRole("link",{name:/ci-context\.png/}).count(),0);
    await page.getByRole("link",{name:"Записать действие"}).click();
    await opened();
    await panel.locator("#id_text").fill("UI05: документ в составе действия");
    await panel.getByRole("button",{name:"Загрузить файл"}).click();
    await panel.locator(".context-original.collapse.show").waitFor();
    await selectCatalog(panel,"#id_new_documents-document_kind",seed.kind);
    await panel.locator("#id_new_documents-context_note").fill("CI-UI05-NOTE");
    await panel.locator("#id_new_documents-file").setInputFiles({name:"ci-context.png",mimeType:"image/png",buffer:png});
    console.log("PASS hidden draft summary, explicit clear, note-only save and subsequent upload");
    await page.screenshot({path:path.join(evidence,"context-upload-1440.png"),animations:"disabled"});
    await panel.getByRole("button",{name:"Сохранить"}).click();
    await page.locator("#work-card").getByRole("link",{name:/ci-context\.png/}).first().waitFor();
    await panel.waitFor({state:"hidden"});
    assert.equal(page.url(),urlBefore);
    const previewLink=page.getByRole("link",{name:/Просмотреть.*ci-context\.png/}).first();
    const previewResponse=await page.request.get(root + await previewLink.getAttribute("href"));
    assert.equal(previewResponse.status(),200);
    assert.equal(previewResponse.headers()["content-type"],"image/png");
    assert.deepEqual(await previewResponse.body(),png);
    const openedPreview=page.context().waitForEvent("page");
    await previewLink.click();
    const previewPage=await openedPreview;
    await previewPage.waitForURL(/\/preview\/$/, {waitUntil:"domcontentloaded"});
    await previewPage.locator("img").waitFor();
    assert.equal(await previewPage.locator("img").evaluate(img=>img.naturalWidth),640);
    await previewPage.setViewportSize({width:1440,height:900});
    await previewPage.screenshot({path:path.join(evidence,"native-preview-1440.png"),animations:"disabled"});
    await previewPage.close();
    assert.equal(page.url(),urlBefore);
    await page.screenshot({path:path.join(evidence,"context-saved-1440.png"),animations:"disabled"});
    console.log("PASS direct original in work note, protected inline preview, original work stays open");

    await page.getByRole("link",{name:"Зафиксировать ответ"}).click();
    await opened();
    await panel.locator("#id_assessment").selectOption("partial");
    await panel.getByRole("button",{name:"Загрузить файл"}).click();
    await panel.locator(".context-original.collapse.show").waitFor();
    await selectCatalog(panel,"#id_new_documents-document_kind",seed.kind);
    await panel.locator("#id_new_documents-context_note").fill("CI-UI05-PDF");
    const pdf = fs.readFileSync(path.join(__dirname,"fixtures","context-original.pdf"));
    await panel.locator("#id_new_documents-file").setInputFiles({name:"ci-context.pdf",mimeType:"application/pdf",buffer:pdf});
    await panel.getByRole("button",{name:"Сохранить"}).click();
    await page.locator("#work-card").getByRole("link",{name:/ci-context\.pdf/}).first().waitFor();
    await panel.waitFor({state:"hidden"});
    const pdfLink=page.getByRole("link",{name:/Просмотреть.*ci-context\.pdf/}).first();
    const pdfResponse=await page.request.get(root + await pdfLink.getAttribute("href"));
    assert.equal(pdfResponse.status(),200);
    assert.equal(pdfResponse.headers()["content-type"],"application/pdf");
    assert.deepEqual(await pdfResponse.body(),pdf);
    const openedPdf=page.context().waitForEvent("page");
    await pdfLink.click();
    const pdfPage=await openedPdf;
    await pdfPage.waitForURL(/\/preview\/$/, {waitUntil:"domcontentloaded"});
    // Встроенный просмотрщик PDF принадлежит браузеру, его DOM не является контрактом VEQTA.
    // Контракт — корректные байты inline PDF и защищённая вкладка.
    await pdfPage.waitForLoadState("load");
    await pdfPage.setViewportSize({width:1440,height:900});
    await pdfPage.waitForTimeout(1200); // Даём встроенному просмотру PDF завершить отрисовку перед визуальной проверкой.
    await pdfPage.screenshot({path:path.join(evidence,"native-pdf-1440.png"),animations:"disabled"});
    fs.writeFileSync(path.join(evidence,"pdf-viewer-diagnostic.json"), JSON.stringify({
      url: pdfPage.url(), frames: pdfPage.frames().map(frame=>frame.url()),
      html: (await pdfPage.content().catch(error=>String(error))).slice(0,2000)
    }));
    await pdfPage.close();
    assert.equal(page.url(),urlBefore);
    console.log("PASS direct PDF in response, byte identity and protected inline tab");


    await go("/documents/new/");
    // A08: тот же справочный компонент в отдельной форме архива.
    const docDepartments = page.locator("#id_departments + .ts-wrapper");
    await docDepartments.locator(".ts-control").click();
    await docDepartments.locator(".dropdown-input").fill("несуществующий участок");
    await docDepartments.getByText("Ничего не найдено", {exact:true}).waitFor();
    await docDepartments.locator(".dropdown-input").fill("УЧАСТОК 1");
    const documentDepartment = docDepartments.locator(".ts-dropdown [data-selectable]").filter({hasText:"Участок 1"});
    await documentDepartment.waitFor();
    const departmentValue = await documentDepartment.getAttribute("data-value");
    await documentDepartment.click();
    assert.equal(await page.locator("#id_departments").inputValue(), departmentValue);
    await page.keyboard.press("Escape");
    await docDepartments.locator(".clear-button").click();
    console.log("PASS A08: archive department picker Cyrillic, no-results and native selected ID");
    const grouped = "#id_direction_leaf";
    await selectCatalog(page, grouped, seed.direction + ":" + seed.operation);
    assert.equal(await page.locator("#id_operation_kind").inputValue(),String(seed.operation));
    await selectCatalog(page, grouped, seed.direct_direction + ":");
    assert.equal(await page.locator("#id_direction").inputValue(),String(seed.direct_direction));
    assert.equal(await page.locator("#id_operation_kind").inputValue(),"");
    await selectCatalog(page, grouped, seed.direction + ":" + seed.operation);
    assert.equal(await page.locator("#id_direction").inputValue(),String(seed.direction));
    assert.equal(await page.locator("#id_operation_kind").inputValue(),String(seed.operation));
    console.log("PASS P2 grouped leaf selector preserves canonical P1 pair");
    await selectCatalog(page,"#id_document_kind",seed.kind);
    await page.locator("#id_context_note").fill("CI-BROWSER-ORIGINAL");
    await page.locator("#id_file").setInputFiles({name:"ci-original.txt",mimeType:"text/plain",buffer:original});
    await submit(page.getByRole("button",{name:"Сохранить"}));
    assert.match(page.url(), /\/documents\/\d+\//);
    const url = new URL(page.url()).pathname;
    fs.writeFileSync(path.join(evidence,"browser-original.json"), JSON.stringify({url}));
    const downloadPromise = page.waitForEvent("download");
    await page.getByRole("link", {name:"Скачать файл"}).click();
    const download = await downloadPromise;
    assert.deepEqual(fs.readFileSync(await download.path()), original);
    console.log("PASS original registration and byte-identical private download");
    const nativePage = await browser.newPage({javaScriptEnabled:false, storageState:await page.context().storageState(), viewport:{width:1024,height:768}});
    await nativePage.goto(root + "/control/");
    assert.equal(await nativePage.locator("details[open] tbody tr").count() >= 14, true);
    assert.equal(await nativePage.locator(".control-chart:visible").count(), 0);
    await nativePage.goto(root + "/documents/");
    await nativePage.locator("#id_q").fill("CI-000");
    await Promise.all([nativePage.waitForNavigation(),nativePage.getByRole("button",{name:"Найти"}).click()]);
    assert.ok(await nativePage.locator("#document-results tbody").getByText("Служебная записка № CI-000",{exact:true}).isVisible());
    await nativePage.goto(root + "/works/?scope=mine&status=open&q=Путевые");
    await Promise.all([nativePage.waitForNavigation(),nativePage.getByRole("navigation",{name:"Область работ"}).getByRole("link",{name:"Все работы",exact:true}).click()]);
    assert.equal(new URL(nativePage.url()).searchParams.get("scope"),"all");
    assert.equal(new URL(nativePage.url()).searchParams.get("q"),"Путевые");
    assert.ok(await nativePage.getByRole("button",{name:"Выйти"}).isVisible());
    await nativePage.goto(root + "/works/" + seed.work + "/note/");
    await nativePage.locator("#id_text").fill("Обычная отправка формы с документом");
    await selectCatalog(nativePage,"#id_new_documents-document_kind",seed.kind);
    await nativePage.locator("#id_new_documents-context_note").fill("CI-NATIVE-ORIGINAL");
    await nativePage.locator("#id_new_documents-file").setInputFiles(path.join(__dirname,"fixtures","context-original.png"));
    const nativeSubmit = nativePage.locator("form.card button[data-save]");
    const nativeValidity = await nativeSubmit.evaluate(button => ({
      invalid: [...button.form.elements].filter(e => e.validity && !e.validity.valid)
        .map(e => ({name:e.name, message:e.validationMessage})),
      textLength:button.form.elements.text.value.length,
      files:button.form.elements["new_documents-file"].files.length,
      method:button.form.method,
      disabled:button.disabled
    }));
    console.log("Обычная форма перед POST",JSON.stringify(nativeValidity));
    assert.deepEqual(nativeValidity.invalid,[]);
    assert.equal(nativeValidity.files,1);
    assert.ok(nativeValidity.textLength>0);
    assert.equal(nativeValidity.method,"post");
    assert.equal(nativeValidity.disabled,false);
    // Не ждём стабилизации animation frame Playwright при отключённом JavaScript.
    await nativeSubmit.focus();
    await Promise.all([nativePage.waitForNavigation({timeout:15000}),nativePage.keyboard.press("Enter")]);
    assert.ok(await nativePage.getByText("Обычная отправка формы с документом",{exact:true}).isVisible());
    assert.ok(await nativePage.locator("#work-card").getByRole("link",{name:/context-original\.png/}).first().isVisible());
    await nativePage.close();
    console.log("PASS native GET and contextual multipart POST without JavaScript");
    assert.deepEqual(failures, []);
  } finally { await browser.close(); }
}
main().catch(error => { console.error(error); process.exitCode=1; });
