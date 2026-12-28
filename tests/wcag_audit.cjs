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
const report = {standard:"WCAG 2.2 AA",axe:axe.version,states:[],gaps:[],focus:[],spacing:[]};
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
async function keyboardEscape(page,name,trigger,dialog) {
  await page.setViewportSize(viewport);
  await trigger.focus();
  const before=await page.evaluate(()=>document.activeElement?.outerHTML||"");
  await page.keyboard.press("Enter");
  await dialog.waitFor({state:"visible"});
  await page.keyboard.press("Escape");
  await dialog.waitFor({state:"hidden"});
  await page.waitForFunction(previous => {
    const active=document.activeElement;
    return active && (active.outerHTML===previous || active.contains(document.querySelector(previous)));
  },before).catch(()=>{});
  const focus=await page.evaluate(()=>({
    tag:document.activeElement?.tagName,
    id:document.activeElement?.id,
    role:document.activeElement?.getAttribute("role"),
    name:(document.activeElement?.getAttribute("aria-label")||document.activeElement?.innerText||"").trim().slice(0,100)
  }));
  report.focus.push({name,interaction:"Escape closes dialog",restoredFocus:focus});
  assert.ok(focus.tag!=="BODY",name+" did not restore keyboard focus after Escape");
  save();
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
      await page.keyboard.press("Enter");
      const dialog=page.locator("#action-modal");
      await dialog.waitFor({state:"visible"});
      await page.evaluate(() => {
        window.__veqtaDialogEvents = [];
        const modal = document.querySelector("#action-modal");
        modal.addEventListener("click", event => {
          if (event.target.closest('[data-bs-dismiss="modal"]')) window.__veqtaDialogEvents.push("dismiss-click");
        });
        modal.addEventListener("hide.bs.modal", () => window.__veqtaDialogEvents.push("hide"));
        modal.addEventListener("hidden.bs.modal", () => window.__veqtaDialogEvents.push("hidden"));
      });
      const close=dialog.getByRole("button",{name:"Закрыть",exact:true});
      const before=await page.evaluate(() => {
        const modal=document.querySelector("#action-modal");
        const instance=bootstrap.Modal.getInstance(modal);
        const button=modal.querySelector('[data-bs-dismiss="modal"]');
        return {
          modalClass:modal.className,
          instanceExists:Boolean(instance),
          isShown:instance?._isShown,
          isTransitioning:instance?._isTransitioning,
          buttonDisabled:Boolean(button?.disabled),
          buttonClass:button?.className,
          dismissValue:button?.getAttribute("data-bs-dismiss"),
          bootstrapVersion:bootstrap.Modal.VERSION
        };
      });
      await close.focus();
      await page.keyboard.press("Enter");
      await page.waitForTimeout(100);
      const events=await page.evaluate(()=>window.__veqtaDialogEvents);
      const after=await page.evaluate(() => {
        const modal=document.querySelector("#action-modal");
        const instance=bootstrap.Modal.getInstance(modal);
        return {modalClass:modal.className,isShown:instance?._isShown,isTransitioning:instance?._isTransitioning};
      });
      if (!events.includes("hidden")) {
        throw new Error("Keyboard close did not dismiss modal; events="+JSON.stringify(events)+
          "; before="+JSON.stringify(before)+"; after="+JSON.stringify(after));
      }
      await dialog.waitFor({state:"hidden"});
      const restored=await page.evaluate(()=>document.activeElement?.tagName!=="BODY");
      assert.ok(restored,"Keyboard close did not restore focus");
    });
    await safe("category-dropdown",async()=>{await go(page,"/works/new/");await page.locator("#id_direction_leaf + .ts-wrapper .ts-control").click();await page.locator("#id_direction_leaf + .ts-wrapper .ts-dropdown").waitFor();await scan(page,"category-dropdown",{noReflow:true});});
    for(const [name,url] of [["work-form","/works/new/"],["document-form","/documents/new/"],["registry","/works/?scope=all"]]) {
      await safe("keyboard-"+name,async()=>{await go(page,url);await focusWalk(page,name);});
      await safe("spacing-"+name,async()=>{await go(page,url);await spacing(page,name);});
    }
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
      criteria:criteria.length,conformance:"NOT_ESTABLISHED"};
    save();
    console.log("WCAG BASELINE SUMMARY",JSON.stringify(report.summary));
    assert.ok(report.states.length>=10,"Insufficient audit coverage");
    assert.equal(report.gaps.length,0,"WCAG audit contains incomplete states: "+JSON.stringify(report.gaps));
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
