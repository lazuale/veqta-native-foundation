// WCAG 2.2 AA baseline evaluation on synthetic CI data only.
// This is an evidence producer, not a certificate. Findings must not be hidden.
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");
const { chromium } = require("playwright");
const axe = require("axe-core");
const root = "http://127.0.0.1:8766";
const evidence = process.env.EVIDENCE;
const seed = JSON.parse(fs.readFileSync(path.join(evidence, "browser-fixture.json"), "utf8"));
const ppe = JSON.parse(fs.readFileSync(path.join(evidence, "workwear-browser-fixture.json"), "utf8"));
const criteria = JSON.parse(
  fs.readFileSync(path.join(__dirname, "wcag-criteria.json"), "utf8")
).map(item => item.id);
const tags = ["wcag2a","wcag2aa","wcag21a","wcag21aa","wcag22a","wcag22aa"];
const report = {standard:"WCAG 2.2 AA",axe:axe.version,states:[],gaps:[],focus:[],spacing:[],functional:[]};
const viewport = {width:1366,height:768};
const narrow = {width:320,height:768};
const middle = {width:640,height:768};
let serial = 0;
const save = () => fs.writeFileSync(path.join(evidence,"wcag-audit.json"),JSON.stringify(report,null,2));
async function safe(name, task) {
  try { await task(); } catch(error) {
    report.gaps.push({state:name,error:String(error).slice(0,1200)});
    console.log("WCAG COVERAGE GAP",name,String(error).slice(0,240));
    save();
  }
}
async function go(page, route) {
  await page.setViewportSize(viewport);
  const response = await page.goto(root + route, {waitUntil: "commit"});
  await page.locator("body").waitFor({state: "attached"});
  assert.equal(response.status(),200,route);
  if (!route.startsWith("/login") && !route.startsWith("/admin/login")) {
    assert.ok(!new URL(page.url()).pathname.includes("/login/"), "Unexpected login: "+route);
  }
  await page.evaluate(() => document.fonts.ready);
}
async function login(page, username, password, admin=false) {
  await go(page,admin ? "/admin/login/" : "/login/");
  await page.locator("#id_username").fill(username);
  await page.locator("#id_password").fill(password);
  const submit = admin ? page.locator("input[type=submit]") : page.getByRole("button",{name:"Войти"});
  await Promise.all([page.waitForNavigation(),submit.click()]);
  assert.ok(!new URL(page.url()).pathname.includes("/login/"),"Login failed: "+username);
}
async function layout(page) {
  return page.evaluate(() => {
    const doc = document.documentElement;
    const available = doc.clientWidth;
    const overflow = Math.max(0,doc.scrollWidth-available);
    const candidates = [...document.querySelectorAll("body *")].filter(el => {
      if (!el.getClientRects().length || el.closest(".table-responsive,.registry-table") || el.matches("svg,svg *")) return false;
      const r=el.getBoundingClientRect();
      if (r.width<=0 || r.height<=0 || getComputedStyle(el).visibility==="hidden") return false;
      // Do not count off-screen overlays deliberately translated outside the viewport.
      if (el.closest(".offcanvas:not(.show),.modal:not(.show),.visually-hidden") || el.closest(".dropdown-menu:not(.show)")) return false;
      return r.right > available+2 && r.left >= 0;
    }).slice(0,12).map(el=>({tag:el.tagName,id:el.id,classes:String(el.className).slice(0,120)}));
    return {width:innerWidth,available,documentWidth:doc.scrollWidth,overflow,candidates};
  });
}
function rules(results) {
  return results.map(rule=>({id:rule.id,impact:rule.impact,tags:rule.tags,help:rule.help,helpUrl:rule.helpUrl,
    nodes:rule.nodes.map(node=>({target:node.target,html:node.html,failureSummary:node.failureSummary}))}));
}
async function inspectWidgetNames(page) {
  return page.evaluate(() => {
    const widgets = [];
    for (const wrapper of document.querySelectorAll(".ts-wrapper")) {
      if (!wrapper.getClientRects().length) continue;
      const control = wrapper.querySelector(".ts-control[role='combobox']");
      const labelledBy = control?.getAttribute("aria-labelledby");
      const label = labelledBy ? document.getElementById(labelledBy) : null;
      const explicitName = control?.getAttribute("aria-label");
      widgets.push({
        type: "tom-select",
        id: wrapper.previousElementSibling?.id || null,
        role: control?.getAttribute("role") || null,
        labelledBy,
        labelText: label?.textContent?.trim() || null,
        ariaLabel: explicitName,
        named: Boolean((label?.textContent?.trim()) || explicitName?.trim()),
      });
    }
    for (const select of document.querySelectorAll("select.select2-hidden-accessible")) {
      const selection = select.nextElementSibling?.querySelector(".select2-selection");
      const labelledBy = selection?.getAttribute("aria-labelledby");
      const label = labelledBy ? document.getElementById(labelledBy) : null;
      widgets.push({
        type: "django-select2",
        id: select.id || null,
        role: selection?.getAttribute("role") || null,
        labelledBy,
        labelText: label?.textContent?.trim() || null,
        ariaLabel: selection?.getAttribute("aria-label") || null,
        named: Boolean((label?.textContent?.trim()) || selection?.getAttribute("aria-label")?.trim()),
      });
    }
    return widgets;
  });
}
async function scan(page, name, options={}) {
  await page.setViewportSize(viewport);
  // Wait until Bootstrap modal/offcanvas transitions have reached their final
  // visual state. Running axe mid-fade samples blended foreground/background
  // colours and produces misleading contrast findings.
  await page.waitForFunction(() => {
    const active = [...document.querySelectorAll(".modal.show, .offcanvas.show")];
    return active.every(element => {
      const style = getComputedStyle(element);
      const opacity = Number.parseFloat(style.opacity || "1");
      return opacity >= 0.999 && !element.classList.contains("showing");
    });
  });
  await page.evaluate(() => new Promise(resolve =>
    requestAnimationFrame(() => requestAnimationFrame(resolve))
  ));
  await page.evaluate(axe.source);
  const results = await page.evaluate(async tags => window.axe.run(document,{runOnly:{type:"tag",values:tags}}),tags);
  const documentTitle = await page.title();
  assert.ok(documentTitle.trim(), name + " has an empty document title");
  const state = {name,documentTitle,path:new URL(page.url()).pathname+new URL(page.url()).search,viewport,
    violations:rules(results.violations),incomplete:rules(results.incomplete),
    passes:results.passes.map(r=>({id:r.id,tags:r.tags,nodes:r.nodes.length})),
    inapplicable:results.inapplicable.map(r=>({id:r.id,tags:r.tags})),layout:[]};
  state.widgetNames = await inspectWidgetNames(page);
  report.states.push(state);
  save();
  const unnamedWidgets = state.widgetNames.filter(widget => !widget.named);
  assert.equal(
    unnamedWidgets.length,
    0,
    name + " contains controls without an accessible name: " + JSON.stringify(unnamedWidgets)
  );
  if (!options.noReflow) {
    for (const size of [middle,narrow]) {
      await page.setViewportSize(size);
      const measured=await layout(page);
      state.layout.push(measured);
      if (measured.overflow>2 && size.width===320 && options.screenshot) {
        const name = "wcag-reflow-"+(++serial)+".png";
        await page.screenshot({path:path.join(evidence,name)});
        measured.screenshot=name;
      }
    }
  }
  await page.setViewportSize(viewport);
  console.log("WCAG",name,"violations",state.violations.length,"review",state.incomplete.length,"overflow",state.layout.map(x=>x.overflow).join("/"));
  save();
}
async function focusWalk(page,name,size=viewport) {
  await page.setViewportSize(size);
  const steps=[];
  const seen=new Set();
  for(let i=0;i<80;i++) {
    await page.keyboard.press("Tab");
    const result=await page.evaluate(() => {
      const el=document.activeElement;
      if (!el || el===document.body) return null;
      const bounds=el.getBoundingClientRect();
      const clipped={left:Math.max(0,bounds.left),right:Math.min(innerWidth,bounds.right),top:Math.max(0,bounds.top),bottom:Math.min(innerHeight,bounds.bottom)};
      let visible=false;
      if (clipped.right>clipped.left && clipped.bottom>clipped.top) {
        for(const x of [.15,.5,.85]) for(const y of [.15,.5,.85]) {
          const hit=document.elementFromPoint(clipped.left+(clipped.right-clipped.left)*x,clipped.top+(clipped.bottom-clipped.top)*y);
          if(hit && (el.contains(hit)||hit.contains(el))) visible=true;
        }
      }
      const labelledBy=(el.getAttribute("aria-labelledby")||"").split(" ").filter(Boolean);
      const labelledText=labelledBy.map(id=>document.getElementById(id)?.textContent?.trim()||"").filter(Boolean).join(" ");
      return {id:el.id,tag:el.tagName,role:el.getAttribute("role"),name:(el.getAttribute("aria-label")||labelledText||el.innerText||el.getAttribute("name")||"").trim().slice(0,100),visible,html:el.outerHTML.slice(0,300)};
    });
    if(!result) break;
    const key=result.html;
    if(seen.has(key)) break;
    seen.add(key);
    steps.push(result);
  }
  const potentialObscured=steps.filter(s=>!s.visible);
  report.focus.push({name,viewport:size,steps,potentialObscured});
  // A keyboard route must not move focus onto an element that is completely
  // outside the visible viewport or covered by another element.
  assert.equal(potentialObscured.length,0,
    name+" has keyboard focus on an obscured/off-screen element: "+JSON.stringify(potentialObscured));
  await page.setViewportSize(viewport);
  save();
}
// Each functional journey has explicit expectations and a durable outcome, even
// when one assertion fails. Programmatic focus sets the starting point; subsequent
// editing, selection, activation and traversal use actual keyboard events.
async function functional(name, criteria, task) {
  const item={name,criteria,status:"RUNNING",checks:[]};
  report.functional.push(item);
  const check=(name,value)=>{
    item.checks.push({name,pass:Boolean(value)});
    assert.ok(value,name);
  };
  try {
    await task(check,item);
    item.status="PASS";
  } catch(error) {
    item.status="FAIL";
    item.error=String(error).slice(0,1200);
    report.gaps.push({state:name,error:item.error});
  } finally {
    console.log("FUNCTIONAL",name,item.status,JSON.stringify(item.checks));
    save();
  }
}
async function observeDialog(page,id,eventType) {
  await page.evaluate(({id,eventType}) => {
    const element=document.getElementById(id);
    window.__functionalDialogEvents=[];
    for (const stage of ["shown","hide","hidden"]) {
      element.addEventListener(stage+".bs."+eventType,
        ()=>window.__functionalDialogEvents.push(stage),{once:true});
    }
  },{id,eventType});
}
async function trapAndEscape(page, dialog, returnTarget, check, item) {
  await page.waitForFunction(()=>window.__functionalDialogEvents.includes("shown"));
  check("named dialog exposed",await dialog.evaluate(el=>
    el.getAttribute("role")==="dialog" &&
    el.getAttribute("aria-modal")==="true" &&
    Boolean(document.getElementById(el.getAttribute("aria-labelledby"))?.textContent.trim())));
  check("initial focus within dialog",await dialog.evaluate(el=>el.contains(document.activeElement)));
  item.traversal=[];
  for(const key of ["Tab","Shift+Tab"]) {
    for(let i=0;i<12;i++){
      await page.keyboard.press(key);
      const step=await dialog.evaluate((el,key)=>{
        const active=document.activeElement;
        return {key,inside:el.contains(active),tag:active?.tagName,
          id:active?.id||null,text:(active?.getAttribute("aria-label")||active?.textContent||"").trim().slice(0,80)};
      },key);
      item.traversal.push(step);
      check(key+" keeps focus inside dialog "+(i+1),step.inside);
    }
  }
  check("multiple controls reached",new Set(item.traversal.map(step=>[step.tag,step.id,step.text].join("|"))).size>=2);
  await page.keyboard.press("Escape");
  await page.waitForFunction(()=>window.__functionalDialogEvents.includes("hidden"));
  await dialog.waitFor({state:"hidden"});
  check("complete public lifecycle",await page.evaluate(()=>
    window.__functionalDialogEvents.join(",")==="shown,hide,hidden"));
  check("focus returned to exact opener",await returnTarget.evaluate(el=>document.activeElement===el));
}
async function registryKeyboard(page,route,resultId,name,check) {
  await go(page,route);
  const toggle=page.getByRole("button",{name:"Фильтры"});
  await toggle.waitFor({state:"visible"});
  await page.waitForFunction(()=>window.bootstrap &&
    !document.querySelector("[data-registry-filter-toggle]")?.hasAttribute("data-js-only") &&
    !document.querySelector("[data-registry-filters]")?.hasAttribute("data-collapse-fallback"));
  check("filter initially collapsed",await toggle.getAttribute("aria-expanded")==="false");
  await toggle.focus();
  check("filter toggle is keyboard focus target",await toggle.evaluate(el=>document.activeElement===el));
  await page.keyboard.press("Enter");
  await page.waitForFunction(()=>document.querySelector("[data-registry-filter-toggle]")?.getAttribute("aria-expanded")==="true");
  check("filter disclosure keyboard-opened",await page.locator("[data-registry-filters]").isVisible());
  const query=page.locator("#id_q");
  const needle="F73-no-match-"+name;
  await query.focus();
  const response=page.waitForResponse(r=>new URL(r.url()).searchParams.get("q")===needle && r.request().headers()["hx-request"]==="true");
  await page.keyboard.insertText(needle);
  check("search HTMX response 200",(await response).status()===200);
  await page.getByText("Ничего не найдено",{exact:true}).waitFor();
  await page.waitForFunction(()=>document.activeElement?.id==="id_q");
  check("search retained",await query.inputValue()===needle);
  check("focus restored after swap",await query.evaluate(el=>document.activeElement===el));
  check("filter remains expanded",await toggle.getAttribute("aria-expanded")==="true");
  check("result region remains unique",await page.locator(resultId).count()===1);
}
async function functionalJourneys(page,w) {
  await functional("F73-modal-keyboard-trap",["2.1.1","2.1.2","2.4.3","4.1.2"],async(check,item)=>{
    await go(page,w);
    const menu=page.getByRole("button",{name:"Дополнительные действия",exact:true}).first();
    await menu.focus();
    await page.keyboard.press("Enter");
    const cancel=page.getByRole("link",{name:"Отменить работу",exact:true});
    await cancel.waitFor({state:"visible"});
    await observeDialog(page,"action-modal","modal");
    await cancel.focus();
    await page.keyboard.press("Enter");
    await trapAndEscape(page,page.locator("#action-modal"),menu,check,item);
  });
  await functional("F73-offcanvas-keyboard-trap",["2.1.1","2.1.2","2.4.3","4.1.2"],async(check,item)=>{
    await go(page,w);
    const trigger=page.getByRole("link",{name:"Записать действие"});
    await observeDialog(page,"action-panel","offcanvas");
    await trigger.focus();
    await page.keyboard.press("Enter");
    await trapAndEscape(page,page.locator("#action-panel"),trigger,check,item);
  });
  await functional("F73-work-registry-keyboard",["2.1.1","2.4.3","4.1.2"],check=>
    registryKeyboard(page,"/works/?scope=all","#work-results","work",check));
  await functional("F73-document-registry-keyboard",["2.1.1","2.4.3","4.1.2"],check=>
    registryKeyboard(page,"/documents/","#document-results","document",check));
  await functional("F73-category-keyboard-select",["2.1.1","2.1.2","4.1.2"],async(check)=>{
    await go(page,"/works/new/");
    const wrapper=page.locator("#id_direction_leaf + .ts-wrapper");
    const control=wrapper.locator(".ts-control[role=combobox]");
    await control.waitFor();
    await control.focus();
    await page.keyboard.press("ArrowDown");
    const search=wrapper.locator(".dropdown-input");
    await search.waitFor({state:"visible"});
    check("combobox expanded",await control.getAttribute("aria-expanded")==="true");
    await page.waitForFunction(()=>document.querySelector("#id_direction_leaf + .ts-wrapper .dropdown-input")===document.activeElement);
    check("dropdown search receives focus",await search.evaluate(el=>document.activeElement===el));
    await page.keyboard.insertText("Исправление");
    await page.waitForFunction(()=>document.querySelectorAll("#id_direction_leaf + .ts-wrapper .ts-dropdown [data-selectable]").length===1);
    await page.keyboard.press("Enter");
    await page.waitForFunction(expected=>document.querySelector("#id_operation_kind")?.value===String(expected),seed.operation);
    check("selected operation submitted as native ID",await page.locator("#id_operation_kind").inputValue()===String(seed.operation));
    check("selected direction submitted as native ID",await page.locator("#id_direction").inputValue()===String(seed.direction));
    check("dropdown closed",await control.getAttribute("aria-expanded")==="false");
    check("focus returned to combobox",await control.evaluate(el=>document.activeElement===el));
    await page.keyboard.press("Tab");
    check("Tab leaves the single-select widget",await wrapper.evaluate(el=>!el.contains(document.activeElement)));
  });
  await functional("F73-note-transport-error",["2.1.1","2.4.3","3.3.1","4.1.3"],async(check)=>{
    await go(page,w);
    const trigger=page.getByRole("link",{name:"Записать действие"});
    await observeDialog(page,"action-panel","offcanvas");
    await trigger.focus();
    await page.keyboard.press("Enter");
    await page.waitForFunction(()=>window.__functionalDialogEvents.includes("shown"));
    const panel=page.locator("#action-panel");
    const draft="F73 synthetic unsaved draft";
    const field=panel.locator("#id_text");
    await field.focus();
    await page.keyboard.insertText(draft);
    const pattern="**"+w+"note/**";
    let posts=0;
    const rejected=route=>{
      if(route.request().method()!=="POST") return route.continue();
      posts++;
      return route.fulfill({status:503,body:"Synthetic F73 failure"});
    };
    await page.route(pattern,rejected);
    try {
      const saveButton=panel.getByRole("button",{name:"Сохранить"});
      await saveButton.focus();
      await page.keyboard.press("Enter");
      const alert=panel.locator("[data-transport-error]");
      await alert.waitFor();
      check("failure exposed as alert",await alert.getAttribute("role")==="alert");
      check("failure has understandable text",/Действие не подтверждено/.test(await alert.innerText()));
      check("draft survives failed POST",await field.inputValue()===draft);
      check("exactly one attempted POST",posts===1);
      check("focus stays in open dialog",await panel.evaluate(el=>el.contains(document.activeElement)));
      await page.keyboard.press("Escape");
      await page.waitForFunction(()=>window.__functionalDialogEvents.includes("hidden"));
      check("focus restored on dismissal",await trigger.evaluate(el=>document.activeElement===el));
    } finally { await page.unroute(pattern,rejected); }
  });
}
async function spacing(page,name) {
  await page.setViewportSize(viewport);
  await page.addStyleTag({content:"* {line-height:1.5 !important; letter-spacing:.12em !important; word-spacing:.16em !important;} p {margin-bottom:2em !important;}"});
  const result=await layout(page);
  result.applied=await page.evaluate(()=>parseFloat(getComputedStyle(document.body).letterSpacing)>0);
  result.name=name;
  report.spacing.push(result);
  save();
}
async function pages(page, entries) {
  for(const [name,url] of entries) await safe(name,async()=>{await go(page,url);await scan(page,name,{screenshot: ["login","works","documents","new-work","new-document","workwear","admin"].includes(name)});});
}
async function main(){
  const browser=await chromium.launch({executablePath:process.env.CHROME_BIN,headless:true});
  report.browser=browser.version();
  try{
    const page=await browser.newPage({viewport,locale:"ru-RU"});
    page.setDefaultTimeout(10000);
    await pages(page,[["login","/login/"]]);
    await login(page,"nf-browser","NF-ci-browser-only-2026!");
    const w="/works/"+seed.work+"/";
    const d="/documents/"+seed.latest+"/";
    await pages(page,[
      ["home","/"],["works","/works/?scope=all"],["works-empty","/works/?q=WCAG-no-match-999"],["documents","/documents/"],["documents-empty","/documents/?q=WCAG-no-match-999"],
      ["control","/control/"],["new-work","/works/new/"],["completed-work","/works/done/"],["new-document","/documents/new/"],
      ["work-card",w],["document-card",d],["document-edit",d+"edit/"],["document-revision",d+"revision/"],
      ...["edit/","assign/","note/","attention/","cancel/","requests/new/","attach/basis/existing/","attach/basis/new/"].map(s=>["work-"+s,w+s])
    ]);
    await go(page,w);
    const actions=await page.locator("a[href]").evaluateAll(nodes=>[...new Set(nodes.map(a=>new URL(a.href).pathname).filter(p=>/\/works\/\d+\/(requests\/\d+\/(answer|contact|control|cancel|correct)|history\/\d+\/correct|attachment\/\d+\/correct)\/$/.test(p)))]);
    await pages(page,actions.map((p,i)=>["work-related-action-"+i,p]));
    await safe("expanded-filter",async()=>{await go(page,"/works/?scope=all");await page.getByRole("button",{name:"Фильтры"}).click();await page.locator("#work-filters.show").waitFor();await scan(page,"expanded-filter");});
    await safe("action-overlay",async()=>{await go(page,w);await page.getByRole("link",{name:"Записать действие"}).click();await page.locator("#action-panel.show").waitFor();await scan(page,"action-overlay",{noReflow:true});await focusWalk(page,"action-overlay");});
    await safe("confirm-overlay",async()=>{await go(page,w);await page.getByRole("button",{name:"Дополнительные действия",exact:true}).first().click();await page.getByRole("link",{name:"Отменить работу",exact:true}).click();await page.locator("#action-modal.show").waitFor();await scan(page,"confirm-overlay",{noReflow:true});});
    await safe("keyboard-confirm-dialog",async()=>{
      await go(page,w);
      const menu=page.getByRole("button",{name:"Дополнительные действия",exact:true}).first();
      await menu.focus();
      await page.keyboard.press("Enter");
      const cancel=page.getByRole("link",{name:"Отменить работу",exact:true});
      await cancel.waitFor({state:"visible"});
      await cancel.focus();
      // A visible .modal is not yet a ready dialog: Bootstrap ignores hide()
      // during its opening transition. Observe the public lifecycle events.
      await page.evaluate(() => {
        const modal = document.querySelector("#action-modal");
        window.__veqtaDialogEvents = [];
        for (const [type, name] of [
          ["shown.bs.modal", "shown"],
          ["hide.bs.modal", "hide"],
          ["hidden.bs.modal", "hidden"],
        ]) {
          modal.addEventListener(type, () => window.__veqtaDialogEvents.push(name), {once:true});
        }
      });
      await page.keyboard.press("Enter");
      const dialog=page.locator("#action-modal");
      await page.waitForFunction(() => window.__veqtaDialogEvents.includes("shown"));
      await dialog.waitFor({state:"visible"});
      const close=dialog.getByRole("button",{name:"Закрыть",exact:true});
      await close.focus();
      await page.keyboard.press("Enter");
      await page.waitForFunction(() => window.__veqtaDialogEvents.includes("hidden"));
      await dialog.waitFor({state:"hidden"});
      const events=await page.evaluate(() => window.__veqtaDialogEvents);
      assert.deepEqual(events, ["shown", "hide", "hidden"], "Unexpected modal lifecycle");
      assert.ok(await menu.evaluate(element => document.activeElement === element),
        "Keyboard close did not restore focus to the visible dropdown trigger");
    });
    await safe("category-dropdown",async()=>{await go(page,"/works/new/");await page.locator("#id_direction_leaf + .ts-wrapper .ts-control").click();await page.locator("#id_direction_leaf + .ts-wrapper .ts-dropdown").waitFor();await scan(page,"category-dropdown",{noReflow:true});});
    for(const [name,url] of [["work-form","/works/new/"],["document-form","/documents/new/"],["registry","/works/?scope=all"]]) {
      await safe("keyboard-"+name,async()=>{await go(page,url);await focusWalk(page,name);});
      await safe("spacing-"+name,async()=>{await go(page,url);await spacing(page,name);});
    }
    await functionalJourneys(page,w);
    const ww=await browser.newPage({viewport,locale:"ru-RU"});
    ww.setDefaultTimeout(10000);
    await login(ww,"nf-workwear-browser","NF-ci-workwear-only-2026!");
    const req="/workwear/"+ppe.request_id+"/";
    await pages(ww,[["workwear","/workwear/"],["workwear-new","/workwear/new/"],["workwear-card",req],["workwear-selection",req+"preview/"],["workwear-history","/workwear/employees/"+ppe.history_employee+"/history/"]]);
    const admin=await browser.newPage({viewport,locale:"ru-RU"});
    admin.setDefaultTimeout(10000);
    await login(admin,"nf-staff-admin","NF-ci-staff-admin-only-2026!",true);
    await pages(admin,[["staff-admin","/admin/"]]);
    const superadmin=await browser.newPage({viewport,locale:"ru-RU"});
    superadmin.setDefaultTimeout(10000);
    await login(superadmin,"nf-catalog-browser","NF-ci-catalog-only-2026!",true);
    await pages(superadmin,[["admin","/admin/"],["admin-import","/admin/catalogs/catalogimport/import/"]]);
    await go(superadmin,"/admin/");
    const lists=await superadmin.locator("a[href]").evaluateAll(nodes=>[...new Set(nodes.map(a=>new URL(a.href).pathname).filter(p=>/^\/admin\/[^/]+\/[^/]+\/$/.test(p)&&!p.endsWith("/add/")))]);
    for(const url of lists){
      await safe("admin-model-"+url,async()=>{
        await go(superadmin,url);
        await scan(superadmin,"admin-list-"+url);
        const first=await superadmin.locator("#result_list tbody th a[href]").evaluateAll(nodes=>nodes[0]?.getAttribute("href")||null);
        const add=await superadmin.locator(".object-tools a.addlink").evaluateAll(nodes=>nodes[0]?.getAttribute("href")||null);
        if(first) {const route=new URL(first,superadmin.url()).pathname;await go(superadmin,route);await scan(superadmin,"admin-detail-"+url);}
        if(add) {const route=new URL(add,root+url).pathname;await go(superadmin,route);await scan(superadmin,"admin-add-"+url);}
      });
    }
  }finally{
    await browser.close();
    report.criteria=criteria.map(id=>{
      const tag="wcag"+id.replaceAll(".","");
      const findings=report.states.flatMap(s=>s.violations.filter(r=>r.tags.includes(tag)).map(r=>({state:s.name,rule:r.id,nodes:r.nodes.length})));
      const incomplete=report.states.flatMap(s=>s.incomplete.filter(r=>r.tags.includes(tag)).map(r=>({state:s.name,rule:r.id})));
      return {id,status:findings.length?"AUTOMATED_FINDING":"MANUAL_REVIEW_REQUIRED",findings,incomplete};
    });
    report.summary={states:report.states.length,gaps:report.gaps.length,violations:report.states.reduce((n,s)=>n+s.violations.length,0),
      failedRules:[...new Set(report.states.flatMap(s=>s.violations.map(r=>r.id)))],
      overflowStates:report.states.filter(s=>s.layout.some(l=>l.overflow>2)).length,
      criteria:criteria.length,functional: {total:report.functional.length,passed:report.functional.filter(x=>x.status==="PASS").length,failed:report.functional.filter(x=>x.status==="FAIL").length},conformance:"NOT_ESTABLISHED"};
    save();
    console.log("WCAG BASELINE SUMMARY",JSON.stringify(report.summary));
    assert.ok(report.states.length>=73,"Audit coverage regressed below accepted F07.2 baseline");
    assert.equal(report.summary.violations,0,"New automatic WCAG findings: "+JSON.stringify(report.summary.failedRules));
    assert.equal(report.summary.overflowStates,0,"Document overflow regressed");
    assert.equal(report.functional.length,6,"Functional journey inventory is incomplete");
    assert.equal(report.summary.functional.failed,0,"Functional accessibility checks failed");
    assert.equal(report.gaps.length,0,"WCAG audit contains incomplete states: "+JSON.stringify(report.gaps));
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
