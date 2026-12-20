// Browser dependency is installed only inside the disposable CI runner.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");
const root = "http://127.0.0.1:8766";
const evidence = process.env.EVIDENCE;
const seed = JSON.parse(fs.readFileSync(path.join(evidence, "browser-fixture.json"), "utf8"));
const original = Buffer.from("VEQTA synthetic original\n");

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
      await page.getByRole("link", {name: "Скачать оригинал"}).click();
      const download = await downloadPromise;
      assert.deepEqual(fs.readFileSync(await download.path()), original);
      console.log("PASS fresh browser login and byte-identical download after app restart");
      return;
    }

    await login();
    console.log("PASS Django session login");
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
        if (name === "card") {
          assert.ok(await page.getByRole("heading", {name: "Ожидаемые ответы"}).isVisible());
          assert.ok(await page.getByRole("heading", {name: "Хронология"}).isVisible());
          assert.ok(await page.getByRole("link", {name: "Записать действие"}).isVisible());
        }
        const dimensions = await page.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
        assert.ok(dimensions[0] <= dimensions[1] + 1, `${name} ${width}: ${dimensions}`);
        await page.screenshot({path:path.join(evidence, `${name}-${width}.png`)});
      }
      console.log(`PASS 8 screens at ${width}×${height}`);
    }

    // Native Django querystring links / HTMX fragment; scope and applied search survive a view round-trip.
    await go("/works/?scope=mine&status=open&q=Путевые");
    const allLink = page.getByRole("navigation", {name:"Область работ"}).getByRole("link", {name:"Все", exact:true});
    const scopeResponse = page.waitForResponse(r => r.url().includes("scope=all") && r.request().headers()["hx-request"] === "true");
    await allLink.click();
    assert.equal((await scopeResponse).status(), 200);
    await page.waitForFunction(() => new URL(location.href).searchParams.get("scope")==="all");
    assert.equal(new URL(page.url()).searchParams.get("q"), "Путевые");
    assert.equal(await page.locator(".app-navbar").count(), 1);
    await page.getByRole("navigation",{name:"Быстрые фильтры"}).getByRole("link",{name:"Ожидают ответ",exact:true}).click();
    await page.waitForFunction(() => new URL(location.href).searchParams.get("focus")==="waiting");
    assert.equal(new URL(page.url()).searchParams.get("scope"),"all");
    assert.equal(new URL(page.url()).searchParams.get("q"),"Путевые");
    const iconResponse = await page.request.get(root+"/static/activity/vendor/lucide/0.456.0/icons.svg");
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
    await page.getByRole("link",{name:"Далее →"}).click();
    assert.equal((await nextResponse).status(),200);
    await page.waitForFunction(first => document.querySelector("#document-results tbody tr").textContent !== first, firstPageName);
    assert.equal(await page.locator(".app-navbar").count(),1);
    assert.match(page.url(), /page=2/);
    await page.goBack();
    await page.waitForFunction(first => document.querySelector("#document-results tbody tr")?.textContent === first, firstPageName);
    assert.equal(await page.locator(".app-navbar").count(),1);
    console.log("PASS HTMX pagination and browser back");

    await go("/documents/");
    await page.locator("#id_q").fill("CI-000");
    const fragmentResponse = page.waitForResponse(r => r.url().includes("/documents/?") && r.request().headers()["hx-request"] === "true");
    assert.equal((await fragmentResponse).status(),200);
    await page.waitForFunction(() => document.querySelectorAll("#document-results tbody tr").length === 1 && document.querySelector("#document-results tbody").textContent.includes("CI-000"));
    assert.equal(await page.locator(".app-navbar").count(),1);
    console.log("PASS native HTMX registry filtering");

    const picker = `/works/${seed.work}/attach/basis/existing/`;
    await go(picker);
    assert.ok(await page.locator("#id_document option").count() <= 26);
    await page.locator("[name=document_q]").fill("CI-000");
    await page.waitForFunction(() => document.querySelectorAll("#id_document option").length === 2);
    await page.locator("#id_document").selectOption(String(seed.old));
    await submit(page.getByRole("button", {name:"Сохранить"}));
    assert.ok(page.url().includes(`/works/${seed.work}/`));
    assert.ok(await page.getByText("Служебная записка № CI-000",{exact:true}).first().isVisible());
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

    await page.setViewportSize({width:1440,height:900});
    await go("/works/new/");
    await page.locator(".catalog-picker").first().getByRole("button").click();
    const options = page.locator(".catalog-picker").first().locator("input[type=checkbox]");
    assert.ok(await options.count() >= 2);
    await options.nth(0).check();
    await options.nth(1).check();
    assert.equal(await page.locator(".catalog-picker").first().locator("input:checked").count(),2);
    await page.screenshot({path:path.join(evidence,"catalog-dropdown-1440.png"),animations:"disabled"});
    await page.keyboard.press("Escape");
    assert.equal(await options.nth(0).isVisible(),false);
    // Search long single-value catalog, leave native value authoritative.
    const single = page.locator(".single-picker").filter({has:page.locator("#id_operation_kind")});
    await single.locator("[data-bs-toggle=dropdown]").click();
    await single.locator("input[type=search]").fill("Исправление");
    assert.equal(await single.locator(".catalog-options button:visible").count(),1);
    await single.getByRole("button",{name:"Исправление",exact:true}).click();
    assert.equal(await page.locator("#id_operation_kind").inputValue(),String(seed.operation));
    await page.locator("#id_direction").selectOption(String(seed.direction));
    await page.getByRole("button",{name:"Прошлый месяц",exact:true}).click();
    assert.match(await page.locator("#id_period_start").inputValue(), /^\d{4}-\d{2}-01$/);
    await page.waitForFunction(()=>document.querySelector("#name-preview")?.textContent.includes("Исправление Путевые листы"));
    assert.match(await page.locator("#name-preview").innerText(),/Организация/);
    await page.screenshot({path:path.join(evidence,"name-preview-1440.png"),animations:"disabled"});
    await single.locator("[data-bs-toggle=dropdown]").click();
    await single.locator("input[type=search]").fill("Сог");
    await page.screenshot({path:path.join(evidence,"single-search-1440.png"),animations:"disabled"});
    await page.keyboard.press("Escape");
    await page.getByRole("button",{name:"Очистить",exact:true}).click();
    assert.equal(await page.locator("#id_period_end").inputValue(),"");
    console.log("PASS searchable single catalog, preset dates and shared name preview");

    await go("/works/?scope=all&q=Путевые");
    await page.locator("#id_sort").selectOption("old");
    await page.waitForFunction(()=>new URL(location.href).searchParams.get("sort")==="old");
    assert.equal(new URL(page.url()).searchParams.get("q"),"Путевые");
    const origin = page.url();
    await page.locator("#work-results .record-link").filter({hasText:"Исправление Путевые листы"}).first().click();
    await page.locator("#work-card .record-link").filter({hasText:"CI-001"}).first().click();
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
    assert.equal(await panel.locator(".optional-archive").isVisible(),false);
    // Deliberately fail the transport without committing a business action.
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
    await panel.getByRole("button",{name:"Сохранить"}).click();
    await page.getByText("UI03 inline note",{exact:true}).waitFor();
    assert.equal(page.url(),urlBefore);
    await panel.waitFor({state:"hidden"});

    // Acknowledged POST followed by a failed refresh must not be sent again.
    for (const mode of ["http", "network"]) {
      await page.getByRole("link",{name:"Записать действие"}).click();
      await opened();
      const note = "QUALITY saved before failed refresh " + mode;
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
      if (mode === "http") await page.screenshot({path:path.join(evidence,"quality-refresh-error.png")});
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
    // Deliberately stale anchor; the server must reject the mutation.
    await modal.locator("#id_anchor").evaluate(e=>e.value="-1");
    await page.screenshot({path:path.join(evidence,"confirm-modal-1440.png"),animations:"disabled"});
    await modal.getByRole("button",{name:"Отменить работу",exact:true}).click();
    await modal.getByText("Действие не выполнено",{exact:true}).waitFor();
    await modal.getByRole("button",{name:"Закрыть"}).click();
    await modal.waitFor({state:"hidden"});
    assert.equal(page.url(),urlBefore);
    assert.ok(await page.getByText("Открыта · Ожидает ответ",{exact:true}).isVisible());

    await page.getByRole("link",{name:"Загрузить файл"}).click();
    await opened();
    assert.ok(await panel.locator("#id_file").isVisible());
    await panel.locator("#id_document_kind").selectOption(String(seed.kind));
    await panel.locator("#id_number").fill("CI-UI03-INLINE-FILE");
    await panel.locator("#id_file").setInputFiles({name:"ci-inline-original.txt",mimeType:"text/plain",buffer:original});
    await panel.getByRole("link",{name:"Основание",exact:true}).click();
    assert.match(await panel.locator("form").getAttribute("action"),/attach\/basis\/new/);
    assert.equal(await panel.locator("#id_number").inputValue(),"CI-UI03-INLINE-FILE");
    assert.equal(await panel.locator("#id_file").evaluate(e=>e.files.length),1);
    await page.screenshot({path:path.join(evidence,"attachment-upload-1440.png"),animations:"disabled"});
    await panel.getByRole("button",{name:"Сохранить"}).click();
    await page.locator("#work-card .record-link").filter({hasText:"CI-UI03-INLINE-FILE"}).first().waitFor();
    await panel.waitFor({state:"hidden"});
    assert.equal(page.url(),urlBefore);
    const attachedRow=page.locator("#work-card .record-link").filter({hasText:"CI-UI03-INLINE-FILE"}).first().locator("..");
    assert.match(await attachedRow.innerText(),/Основание/);
    console.log("PASS Bootstrap dropdown, in-place note, request context, modal conflict, purpose change preserves file, direct contextual upload");

    await page.getByRole("link",{name:"Записать действие"}).click();
    await opened();
    await panel.locator("#id_text").fill("UI05: оригинал в составе действия");
    await panel.getByRole("button",{name:"Загрузить оригинал"}).click();
    await panel.locator(".context-original.collapse.show").waitFor();
    await panel.locator("#id_new_documents-document_kind").selectOption(String(seed.kind));
    await panel.locator("#id_new_documents-number").fill("CI-UI05-NOTE");
    const png = fs.readFileSync(path.join(__dirname,"fixtures","context-original.png"));
    await panel.locator("#id_new_documents-file").setInputFiles({name:"ci-context.png",mimeType:"image/png",buffer:png});
    await panel.getByRole("button",{name:"Загрузить оригинал"}).click();
    await panel.locator(".context-original").waitFor({state:"hidden"});
    assert.match(await panel.locator("[data-upload-summary]").innerText(),/ci-context.png/);
    await page.screenshot({path:path.join(evidence,"quality-hidden-draft.png")});
    await panel.getByRole("button",{name:"Загрузить оригинал"}).click();
    await panel.locator(".context-original.collapse.show").waitFor();
    await panel.getByRole("button",{name:"Убрать оригинал"}).click();
    await panel.locator(".context-original").waitFor({state:"hidden"});
    assert.equal(await panel.locator("#id_new_documents-file").evaluate(e=>e.files.length),0);
    assert.equal(await panel.locator("#id_new_documents-document_kind").inputValue(),"");
    assert.equal(await panel.locator("#id_new_documents-number").inputValue(),"");
    assert.equal(await panel.locator("[data-upload-summary]").innerText(),"");
    await panel.locator("#id_text").fill("QUALITY cleared original, note only");
    await panel.getByRole("button",{name:"Сохранить"}).click();
    await page.getByText("QUALITY cleared original, note only",{exact:true}).waitFor();
    await panel.waitFor({state:"hidden"});
    assert.equal(await page.locator("#work-card .record-link").filter({hasText:"CI-UI05-NOTE"}).count(),0);
    await page.getByRole("link",{name:"Записать действие"}).click();
    await opened();
    await panel.locator("#id_text").fill("UI05: оригинал в составе действия");
    await panel.getByRole("button",{name:"Загрузить оригинал"}).click();
    await panel.locator(".context-original.collapse.show").waitFor();
    await panel.locator("#id_new_documents-document_kind").selectOption(String(seed.kind));
    await panel.locator("#id_new_documents-number").fill("CI-UI05-NOTE");
    await panel.locator("#id_new_documents-file").setInputFiles({name:"ci-context.png",mimeType:"image/png",buffer:png});
    console.log("PASS hidden draft summary, explicit clear, note-only save and subsequent upload");
    await page.screenshot({path:path.join(evidence,"context-upload-1440.png"),animations:"disabled"});
    await panel.getByRole("button",{name:"Сохранить"}).click();
    await page.locator("#work-card .record-link").filter({hasText:"CI-UI05-NOTE"}).first().waitFor();
    await panel.waitFor({state:"hidden"});
    assert.equal(page.url(),urlBefore);
    const previewLink=page.getByRole("link",{name:/Просмотреть.*CI-UI05-NOTE/}).first();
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
    await panel.getByRole("button",{name:"Загрузить оригинал"}).click();
    await panel.locator(".context-original.collapse.show").waitFor();
    await panel.locator("#id_new_documents-document_kind").selectOption(String(seed.kind));
    await panel.locator("#id_new_documents-number").fill("CI-UI05-PDF");
    const pdf = fs.readFileSync(path.join(__dirname,"fixtures","context-original.pdf"));
    await panel.locator("#id_new_documents-file").setInputFiles({name:"ci-context.pdf",mimeType:"application/pdf",buffer:pdf});
    await panel.getByRole("button",{name:"Сохранить"}).click();
    await page.locator("#work-card .record-link").filter({hasText:"CI-UI05-PDF"}).first().waitFor();
    await panel.waitFor({state:"hidden"});
    const pdfLink=page.getByRole("link",{name:/Просмотреть.*CI-UI05-PDF/}).first();
    const pdfResponse=await page.request.get(root + await pdfLink.getAttribute("href"));
    assert.equal(pdfResponse.status(),200);
    assert.equal(pdfResponse.headers()["content-type"],"application/pdf");
    assert.deepEqual(await pdfResponse.body(),pdf);
    const openedPdf=page.context().waitForEvent("page");
    await pdfLink.click();
    const pdfPage=await openedPdf;
    await pdfPage.waitForURL(/\/preview\/$/, {waitUntil:"domcontentloaded"});
    // Chromium's built-in PDF viewer is browser-owned, not a stable product DOM.
    // The contract is valid inline PDF bytes and a committed protected tab.
    await pdfPage.waitForLoadState("load");
    await pdfPage.setViewportSize({width:1440,height:900});
    await pdfPage.waitForTimeout(1200); // settle the browser-owned renderer for visual inspection
    await pdfPage.screenshot({path:path.join(evidence,"native-pdf-1440.png"),animations:"disabled"});
    fs.writeFileSync(path.join(evidence,"pdf-viewer-diagnostic.json"), JSON.stringify({
      url: pdfPage.url(), frames: pdfPage.frames().map(frame=>frame.url()),
      html: (await pdfPage.content().catch(error=>String(error))).slice(0,2000)
    }));
    await pdfPage.close();
    assert.equal(page.url(),urlBefore);
    console.log("PASS direct PDF in response, byte identity and protected inline tab");


    await go("/documents/new/");
    await page.locator("#id_direction").selectOption(String(seed.direction));
    await page.locator("#id_document_kind").selectOption(String(seed.kind));
    await page.locator("#id_number").fill("CI-BROWSER-ORIGINAL");
    await page.locator("#id_file").setInputFiles({name:"ci-original.txt",mimeType:"text/plain",buffer:original});
    await submit(page.getByRole("button",{name:"Сохранить"}));
    assert.match(page.url(), /\/documents\/\d+\//);
    const url = new URL(page.url()).pathname;
    fs.writeFileSync(path.join(evidence,"browser-original.json"), JSON.stringify({url}));
    const downloadPromise = page.waitForEvent("download");
    await page.getByRole("link", {name:"Скачать оригинал"}).click();
    const download = await downloadPromise;
    assert.deepEqual(fs.readFileSync(await download.path()), original);
    console.log("PASS original registration and byte-identical private download");
    const nativePage = await browser.newPage({javaScriptEnabled:false, storageState:await page.context().storageState(), viewport:{width:1024,height:768}});
    await nativePage.goto(root + "/documents/");
    await nativePage.locator("#id_q").fill("CI-000");
    await Promise.all([nativePage.waitForNavigation(),nativePage.getByRole("button",{name:"Найти"}).click()]);
    assert.ok(await nativePage.locator("#document-results tbody").getByText("Служебная записка № CI-000",{exact:true}).isVisible());
    await nativePage.goto(root + "/works/?scope=mine&status=open&q=Путевые");
    await Promise.all([nativePage.waitForNavigation(),nativePage.getByRole("navigation",{name:"Область работ"}).getByRole("link",{name:"Все",exact:true}).click()]);
    assert.equal(new URL(nativePage.url()).searchParams.get("scope"),"all");
    assert.equal(new URL(nativePage.url()).searchParams.get("q"),"Путевые");
    assert.ok(await nativePage.getByRole("button",{name:"Выйти"}).isVisible());
    await nativePage.goto(root + "/works/" + seed.work + "/note/");
    await nativePage.locator("#id_text").fill("QUALITY native POST with original");
    await nativePage.locator("#id_new_documents-document_kind").selectOption(String(seed.kind));
    await nativePage.locator("#id_new_documents-number").fill("CI-QUALITY-NATIVE");
    await nativePage.locator("#id_new_documents-file").setInputFiles(path.join(__dirname,"fixtures","context-original.png"));
    const nativeSubmit = nativePage.locator("form.form-card button[data-save]");
    const nativeValidity = await nativeSubmit.evaluate(button => ({
      invalid: [...button.form.elements].filter(e => e.validity && !e.validity.valid)
        .map(e => ({name:e.name, message:e.validationMessage})),
      textLength:button.form.elements.text.value.length,
      files:button.form.elements["new_documents-file"].files.length,
      method:button.form.method,
      disabled:button.disabled
    }));
    console.log("QUALITY native form before POST",JSON.stringify(nativeValidity));
    assert.deepEqual(nativeValidity.invalid,[]);
    assert.equal(nativeValidity.files,1);
    assert.ok(nativeValidity.textLength>0);
    assert.equal(nativeValidity.method,"post");
    assert.equal(nativeValidity.disabled,false);
    await nativeSubmit.scrollIntoViewIfNeeded();
    await nativePage.screenshot({path:path.join(evidence,"quality-native-post-form.png")});
    // Native keyboard activation, without HTMX or Bootstrap JavaScript.
    await Promise.all([nativePage.waitForNavigation({timeout:15000}),nativeSubmit.press("Enter")]);
    assert.ok(await nativePage.getByText("QUALITY native POST with original",{exact:true}).isVisible());
    assert.ok(await nativePage.locator("#work-card .record-link").filter({hasText:"CI-QUALITY-NATIVE"}).first().isVisible());
    await nativePage.close();
    console.log("PASS native GET and contextual multipart POST without JavaScript");
    assert.deepEqual(failures, []);
  } finally { await browser.close(); }
}
main().catch(error => { console.error(error); process.exitCode=1; });
