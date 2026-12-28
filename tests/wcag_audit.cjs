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
const report = {standard:"WCAG 2.2 AA",axe:axe.version,states:[],gaps:[],focus:[],spacing:[],functional:[],visual:[]};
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
// Collect raw, reviewable evidence for every axe incomplete node.
// No classification below converts an incomplete result into a pass.
async function manualReviewEvidence(page, incomplete) {
  return page.evaluate(rules => rules.flatMap(rule => rule.nodes.map(node => {
    const target = node.target;
    if (target.length !== 1 || typeof target[0] !== "string") {
      return {rule:rule.id,target,resolution:"UNSUPPORTED_SELECTOR"};
    }
    let elements;
    try { elements = [...document.querySelectorAll(target[0])]; }
    catch { return {rule:rule.id,target,resolution:"INVALID_SELECTOR"}; }
    if (elements.length !== 1) return {
      rule:rule.id,target,resolution:"AMBIGUOUS_OR_MISSING",matches:elements.length,
    };
    const el = elements[0];
    const rect = el.getBoundingClientRect();
    const cs = getComputedStyle(el);
    const background=[];
    for (let ancestor=el; ancestor; ancestor=ancestor.parentElement) {
      const style=getComputedStyle(ancestor);
      background.push({tag:ancestor.tagName,id:ancestor.id,color:style.backgroundColor,
        image:style.backgroundImage,opacity:style.opacity,visibility:style.visibility});
    }
    const refs = ["aria-controls","aria-labelledby","aria-describedby","aria-activedescendant"]
      .flatMap(attribute=>(el.getAttribute(attribute)||"").split(/\s+/).filter(Boolean).map(id=>{
        const matches=[...document.querySelectorAll("[id]")].filter(x=>x.id===id);
        const item=matches[0];
        return {attribute,id,count:matches.length,role:item?.getAttribute("role")||null,
          rendered:Boolean(item?.getClientRects().length),text:item?.textContent?.trim().slice(0,200)||null};
      }));
    const points = [0.2,0.5,0.8].flatMap(x=>[0.2,0.5,0.8].map(y=>{
      const px=rect.left+rect.width*x,py=rect.top+rect.height*y;
      const hit=document.elementFromPoint(px,py);
      return {x:px,y:py,inside:hit===el||el.contains(hit),hit:hit?{tag:hit.tagName,id:hit.id,
        classes:typeof hit.className==="string"?hit.className.slice(0,150):""}:null};
    }));
    let contrast=null;
    if (rule.id==="color-contrast") {
      const fragments=[];
      const walker=document.createTreeWalker(el,NodeFilter.SHOW_TEXT);
      for(let node=walker.nextNode();node&&fragments.length<24;node=walker.nextNode()){
        if(!node.textContent.trim()) continue;
        const range=document.createRange();
        range.selectNodeContents(node);
        const style=getComputedStyle(node.parentElement);
        for(const box of range.getClientRects()){
          if(box.width>0&&box.height>0) fragments.push({
            text:node.textContent.trim().slice(0,120),rect:box.toJSON(),
            foreground:style.color,fontSize:style.fontSize,fontWeight:style.fontWeight});
          if(fragments.length>=24)break;
        }
      }
      const layers=[];
      for(let ancestor=el;ancestor;ancestor=ancestor.parentElement){
        const style=getComputedStyle(ancestor);
        layers.push({tag:ancestor.tagName,id:ancestor.id,backgroundColor:style.backgroundColor,
          image:style.backgroundImage,position:style.backgroundPosition,size:style.backgroundSize,
          repeat:style.backgroundRepeat,opacity:style.opacity,filter:style.filter,
          mixBlendMode:style.mixBlendMode});
      }
      contrast={fragments,layers,placeholder:el.matches("input,textarea")?
        {shown:el.matches(":placeholder-shown"),color:getComputedStyle(el,"::placeholder").color,
          opacity:getComputedStyle(el,"::placeholder").opacity}:null,
        nativeSelect:el instanceof HTMLSelectElement?
          {selected:[...el.selectedOptions].map(x=>x.textContent.trim())}:null};
    }
    return {rule:rule.id,target,resolution:"UNIQUE",tag:el.tagName,role:el.getAttribute("role"),
      text:el.innerText?.trim().slice(0,200)||null,rect:rect.toJSON(),foreground:cs.color,
      fontSize:cs.fontSize,fontWeight:cs.fontWeight,background,refs,
      expanded:el.getAttribute("aria-expanded"),hitSamples:points,contrast,
      table:el instanceof HTMLTableElement?{
        caption:el.caption?.textContent?.trim()||null,rows:[...el.rows].map(row=>
          [...row.cells].map(cell=>({tag:cell.tagName,scope:cell.scope,headers:cell.headers,
            text:cell.innerText?.trim().slice(0,160)||null,colSpan:cell.colSpan,rowSpan:cell.rowSpan})))
      }:null};
  })),incomplete);
}

// These checks are independent of axe's incomplete classification. They
// inspect every relevant rendered control and sidebar, even if axe reports PASS.
async function structuralEvidence(page) {
  return page.evaluate(() => {
    const ids = id => id ? [...document.querySelectorAll("[id]")].filter(el=>el.id===id) : [];
    const issues=[];
    const combos=[...document.querySelectorAll(".ts-control[role=combobox]")]
      .map(el=>{
        const expanded=el.getAttribute("aria-expanded");
        const controls=el.getAttribute("aria-controls");
        const active=el.getAttribute("aria-activedescendant");
        const popup=ids(controls),option=ids(active);
        const item={id:el.id,expanded,controls,popupCount:popup.length,
          popupRole:popup[0]?.getAttribute("role")||null,
          popupRendered:Boolean(popup[0]?.getClientRects().length),
          active,activeCount:option.length,activeRole:option[0]?.getAttribute("role")||null,
          activeRendered:Boolean(option[0]?.getClientRects().length),
          activeInPopup:Boolean(popup[0]&&option[0]&&popup[0].contains(option[0]))};
        // Check the state even for hidden controls; a hidden parent may make
        // an otherwise valid open popup non-rendered.
        if (item.popupCount!==1||item.popupRole!=="listbox") issues.push({type:"popup-idref",id:el.id});
        if (expanded==="false"&&active!==null) issues.push({type:"closed-active-descendant",id:el.id});
        if (expanded==="true"&&active&&(!item.activeInPopup||item.activeCount!==1||
            item.activeRole!=="option"||(item.popupRendered&&!item.activeRendered))) {
          issues.push({type:"open-active-descendant",id:el.id});
        }
        return item;
      });
    const tables=[...document.querySelectorAll("#nav-sidebar .module > table")].map(table=>{
      const headers=table.tHead?.rows[0]?[...table.tHead.rows[0].cells]:[];
      const rows=[...table.tBodies].flatMap(body=>[...body.rows]);
      const item={caption:table.caption?.textContent?.trim()||null,
        headers:headers.map(cell=>({text:cell.textContent.trim(),scope:cell.scope})),
        rowWidths:rows.map(row=>row.cells.length),
        links:[...table.querySelectorAll("a[href]")].map(a=>({href:a.getAttribute("href"),text:a.textContent.trim()}))};
      if (!headers.length||!rows.length||rows.some(row=>row.cells.length!==headers.length)) {
        issues.push({type:"sidebar-header-mismatch",caption:item.caption});
      }
      return item;
    });
    const help=[];
    const path=location.pathname;
    const required=path==="/admin/accounts/user/add/"?
      [".field-usable_password fieldset","id_usable_password_helptext"]:
      /^\/admin\/accounts\/user\/[^/]+\/change\/$/.test(path)?
        [".field-password #id_password","id_password_helptext"]:null;
    if (required) {
      const [selector,id]=required;
      const field=document.querySelector(selector);
      const ref=(field?.getAttribute("aria-describedby")||"").split(/\s+/).filter(Boolean);
      const targets=ids(id);
      const localHelp=field?.closest(".form-row")?.querySelector(".help");
      const item={selector,id,fieldFound:Boolean(field),refs:ref,count:targets.length,
        local:Boolean(localHelp&&targets[0]===localHelp),text:targets[0]?.textContent?.trim()||null};
      help.push(item);
      if (!item.fieldFound||!ref.includes(id)||item.count!==1||!item.local||!item.text) {
        issues.push({type:"account-help-idref",selector,id});
      }
    }
    return {combos,tables,help,issues};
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
  state.manualReview = await manualReviewEvidence(page, state.incomplete);
  state.structural = await structuralEvidence(page);
  const reviewCount = state.incomplete.reduce((n,rule)=>n+rule.nodes.length,0);
  assert.equal(state.manualReview.length,reviewCount,name+" incomplete evidence count");
  const keyReview=state.manualReview.length && (
      ["home","documents","category-dropdown","admin","admin-import","admin-detail-/admin/accounts/user/","admin-add-/admin/accounts/user/"].includes(name) ||
      state.manualReview.some(item=>item.refs?.some(ref=>ref.count!==1)));
  const visualContrast=state.manualReview.some(item=>item.rule==="color-contrast");
  if (keyReview||visualContrast) {
    const stem="wcag-manual-"+(report.states.length+1);
    state.manualScreenshot=stem+".png";
    await page.screenshot({path:path.join(evidence,state.manualScreenshot),scale:"css"});
    if (visualContrast) state.visualContrastScreenshot=state.manualScreenshot;
    if (keyReview&&typeof page.locator("body").ariaSnapshot==="function") {
      state.manualAriaSnapshot=stem+".yaml";
      fs.writeFileSync(path.join(evidence,state.manualAriaSnapshot),await page.locator("body").ariaSnapshot());
    }
  }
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
// F07.3.2 extends the accepted six keyboard journeys to other roles and
// representative desktop geometries. Every mutation here is a failed form or
// a selection preview on disposable CI fixtures, never a successful write.
async function expandedFunctionalJourneys(browser,page,ww,admin,superadmin,w,req) {
  await functional("F733C-popup-target-recovery",["2.1.1","2.5.8"],async(check,item)=>{
    await go(page,"/works/new/");
    const wrapper=page.locator("#id_direction_leaf + .ts-wrapper");
    const control=wrapper.locator(".ts-control[role=combobox]");
    const search=wrapper.locator(".dropdown-input");
    const probe=()=>page.evaluate(()=>{
      return ['button[data-period="previous"]','#id_period_start'].map(selector=>{
        const el=document.querySelector(selector);
        const r=el.getBoundingClientRect();
        const hits=[.2,.5,.8].flatMap(x=>[.2,.5,.8].map(y=>{
          const hit=document.elementFromPoint(r.left+r.width*x,r.top+r.height*y);
          return Boolean(hit&&(hit===el||el.contains(hit)));
        }));
        return {selector,rect:r.toJSON(),hits:hits.filter(Boolean).length};
      });
    });
    item.samples=[];
    const capture=async stage=>{
      const targets=await probe();
      const screenshot="wcag-visual-popup-"+stage+".png";
      await page.screenshot({path:path.join(evidence,screenshot),scale:"css"});
      item.samples.push({stage,targets,screenshot});
      return targets;
    };
    const before=await capture("closed");
    for(const t of before)check(t.selector+" closed target geometry and samples",t.rect.width>=24&&t.rect.height>=24&&t.hits===9);
    await control.focus();
    await page.keyboard.press("ArrowDown");
    await search.waitFor({state:"visible"});
    check("category popup opened",await control.getAttribute("aria-expanded")==="true");
    await capture("open");
    await page.keyboard.press("Escape");
    await search.waitFor({state:"hidden"});
    check("Escape closes popup",await control.getAttribute("aria-expanded")==="false");
    check("focus returned",await control.evaluate(el=>document.activeElement===el));
    const after=await capture("dismissed");
    for(const t of after)check(t.selector+" restored geometry and samples",t.rect.width>=24&&t.rect.height>=24&&t.hits===9);
  });

  await functional("F733B-combobox-lifecycle",["2.1.1","4.1.2"],async(check)=>{
    await go(page,"/works/new/");
    const wrapper=page.locator("#id_departments + .ts-wrapper");
    const control=wrapper.locator(".ts-control[role=combobox]");
    const search=wrapper.locator(".dropdown-input");
    await control.waitFor();
    const before=await page.locator("#id_departments option:checked").evaluateAll(items=>items.map(x=>x.value));
    check("closed list does not expose a hidden active option",await control.getAttribute("aria-expanded")==="false"&&await control.getAttribute("aria-activedescendant")===null);
    const validActive=()=>control.evaluate(el=>{
      const popup=document.getElementById(el.getAttribute("aria-controls"));
      const option=document.getElementById(el.getAttribute("aria-activedescendant"));
      return el.getAttribute("aria-expanded")==="true"&&popup?.contains(option)&&
        option?.getAttribute("role")==="option"&&Boolean(option.getClientRects().length);
    });
    for (let cycle=1;cycle<=2;cycle++) {
      await control.focus();
      await page.keyboard.press("ArrowDown");
      await search.waitFor({state:"visible"});
      await page.waitForFunction(()=>document.querySelector("#id_departments + .ts-wrapper .ts-control")?.getAttribute("aria-activedescendant"));
      check("open list has visible active option "+cycle,await validActive());
      await page.keyboard.press("ArrowDown");
      check("active option remains valid during navigation "+cycle,await validActive());
      await page.keyboard.press("Escape");
      await search.waitFor({state:"hidden"});
      check("Escape closes and clears active IDREF "+cycle,await control.getAttribute("aria-expanded")==="false"&&await control.getAttribute("aria-activedescendant")===null);
      check("focus returns to the control "+cycle,await control.evaluate(el=>document.activeElement===el));
    }
    const after=await page.locator("#id_departments option:checked").evaluateAll(items=>items.map(x=>x.value));
    check("no native selection changed on dismiss",JSON.stringify(before)===JSON.stringify(after));
  });

  await functional("F732-workwear-registry",["2.1.1","2.4.3"],async(check)=>{
    await go(ww,"/workwear/");
    const query=ww.locator("#workwear-results #id_q");
    await query.waitFor();
    await query.focus();
    check("initial search focus",await query.evaluate(el=>document.activeElement===el));
    await query.evaluate(el=>window.__f732RegistryBefore=el);
    const q=String(ppe.request_id);
    const response=ww.waitForResponse(r=>new URL(r.url()).pathname==="/workwear/" &&
      new URL(r.url()).searchParams.get("q")===q && r.request().headers()["hx-request"]==="true");
    await ww.keyboard.insertText(q);
    check("HTMX search 200",(await response).status()===200);
    await ww.waitForFunction(id=>new URL(location.href).searchParams.get("q")===String(id) &&
      !window.__f732RegistryBefore.isConnected && document.querySelector("#workwear-results #id_q")?.value===String(id),ppe.request_id);
    await ww.getByRole("link",{name:"№ "+q,exact:true}).waitFor();
    check("query preserved",await query.inputValue()===q);
    check("focus restored to replacement search field",await query.evaluate(el=>document.activeElement===el));
  });
  await functional("F732-workwear-remote-multi",["2.1.1","2.4.3","4.1.2","4.1.3"],async(check)=>{
    await go(ww,req+"preview/");
    const wrapper=ww.locator("#workwear-employees + .ts-wrapper");
    const control=wrapper.locator(".ts-control[role=combobox]");
    const search=wrapper.locator(".dropdown-input");
    await control.waitFor();
    await control.focus();
    check("entry focus inside remote widget",await wrapper.evaluate(el=>el.contains(document.activeElement)));
    await ww.keyboard.press("ArrowDown");
    await search.waitFor();
    check("ArrowDown opens remote list",await control.getAttribute("aria-expanded")==="true");
    await ww.waitForFunction(()=>document.querySelector("#workwear-employees + .ts-wrapper .dropdown-input")===document.activeElement);
    const route=url=>url.pathname===req+"employees/" && url.searchParams.get("q")==="SYN001";
    await ww.route(route,r=>r.fulfill({status:503,body:"Synthetic F732 failure"}),{times:1});
    await ww.keyboard.insertText("SYN001");
    const error=ww.locator("[data-search-error]").first();
    await ww.getByText("Поиск недоступен. Повторите запрос.",{exact:true}).waitFor();
    check("remote failure announced through live region",await error.getAttribute("aria-live")==="polite");
    check("search focus remains after error",await search.evaluate(el=>document.activeElement===el));
    await ww.keyboard.press("Control+a");
    await ww.keyboard.press("Backspace");
    for(const [code,name,index] of [["SYN001","Иванов Иван Иванович",1],["SYN002","Петров Пётр Петрович",2]]){
      const response=ww.waitForResponse(r=>new URL(r.url()).pathname===req+"employees/" &&
        new URL(r.url()).searchParams.get("q")===code && r.status()===200);
      await search.focus();
      await ww.keyboard.press("Control+a");
      await ww.keyboard.insertText(code);
      check("remote lookup "+code,(await response).status()===200);
      const option=wrapper.locator(".ts-dropdown [data-selectable]").filter({hasText:name});
      await option.waitFor();
      const id=await option.getAttribute("data-value");
      await ww.keyboard.press("Enter");
      await ww.waitForFunction(({id,index})=>{
        const select=document.querySelector("#workwear-employees");
        return select.selectedOptions.length===index && [...select.selectedOptions].some(o=>o.value===id);
      },{id,index});
      check("native multi-select retains "+code,await ww.locator("#workwear-employees option:checked").count()===index);
      check("dropdown remains open for next selection",await wrapper.locator(".ts-dropdown").isVisible());
    }
    await ww.keyboard.press("Escape");
    await wrapper.locator(".ts-dropdown").waitFor({state:"hidden"});
    check("Escape restores combobox focus",await control.evaluate(el=>document.activeElement===el));
    await ww.waitForFunction(()=>document.querySelector("#workwear-preview")?.getAttribute("aria-busy")==="false" &&
      document.querySelector("[data-preview-selected]")?.dataset.previewSelected==="2");
    const ids=await ww.locator("#workwear-employees option:checked").evaluateAll(options=>options.map(o=>o.value));
    const hidden=await ww.locator("form[data-workwear-selection] input[name=employee_ids]").inputValue();
    check("native IDs agree with submitted selection",hidden.split(",").sort().join(",")===ids.sort().join(","));
    check("retry cleared live error",!(await error.textContent()).trim());
  });
  await functional("F732-admin-readonly",["2.1.1","2.4.3"],async(check)=>{
    await go(admin,"/admin/");
    const link=admin.locator('a[href="/admin/catalogs/employee/"]').first();
    await link.waitFor();
    await link.focus();
    await Promise.all([admin.waitForURL("**/admin/catalogs/employee/"),admin.keyboard.press("Enter")]);
    check("staff can open permitted catalog",await admin.locator("#result_list").isVisible());
    check("no add action for read-only role",await admin.locator(".object-tools a.addlink").count()===0);
    const record=admin.locator("#result_list tbody th a[href]").first();
    await record.focus();
    await Promise.all([admin.waitForNavigation(),admin.keyboard.press("Enter")]);
    check("read-only detail no save action",await admin.locator('input[name="_save"],input[name="_continue"],input[name="_addanother"]').count()===0);
    const denied=await admin.request.get(root+"/admin/catalogs/employee/add/");
    check("direct add route denied",denied.status()===403);
  });
  await functional("F732-admin-search",["2.1.1","2.4.3"],async(check)=>{
    await go(superadmin,"/admin/catalogs/employee/");
    const search=superadmin.locator("#searchbar");
    await search.waitFor();
    await search.focus();
    const q="F732-no-such-employee-987";
    await superadmin.keyboard.insertText(q);
    await Promise.all([superadmin.waitForURL(url=>url.searchParams.get("q")===q),superadmin.keyboard.press("Enter")]);
    check("search persists query",await search.inputValue()===q);
    check("no falsely matched records",await superadmin.locator("#result_list tbody tr").count()===0);
    check("non-empty page title",Boolean((await superadmin.title()).trim()));
  });
  await functional("F732-login-validation",["2.1.1","3.3.1","3.3.2"],async(check)=>{
    const anonymous=await browser.newPage({viewport,locale:"ru-RU"});
    try {
      await go(anonymous,"/login/");
      const username=anonymous.locator("#id_username");
      const password=anonymous.locator("#id_password");
      await username.focus();
      await anonymous.keyboard.insertText("nf-f732-missing-user");
      await anonymous.keyboard.press("Tab");
      check("Tab reaches password",await password.evaluate(el=>document.activeElement===el));
      await anonymous.keyboard.insertText("synthetic-invalid-password");
      const submit=anonymous.getByRole("button",{name:"Войти"});
      await submit.focus();
      await Promise.all([anonymous.waitForNavigation(),anonymous.keyboard.press("Enter")]);
      const error=anonymous.locator(".errorlist.nonfield");
      await error.waitFor();
      check("failed login reports readable error",Boolean((await error.innerText()).trim()));
      check("username remains available for correction",await username.inputValue()==="nf-f732-missing-user");
      check("not authenticated",new URL(anonymous.url()).pathname==="/login/");
    } finally {await anonymous.close();}
  });
  await functional("F732-note-field-error",["2.1.1","2.4.3","3.3.1","4.1.2"],async(check)=>{
    await go(page,w);
    const trigger=page.getByRole("link",{name:"Записать действие"});
    await observeDialog(page,"action-panel","offcanvas");
    await trigger.focus();
    await page.keyboard.press("Enter");
    await page.waitForFunction(()=>window.__functionalDialogEvents.includes("shown"));
    const panel=page.locator("#action-panel");
    const field=panel.locator("#id_text");
    await field.focus();
    // Native required accepts whitespace, Django CharField rejects the stripped value.
    await page.keyboard.insertText("   ");
    const submit=panel.getByRole("button",{name:"Сохранить"});
    await submit.focus();
    await page.keyboard.press("Enter");
    await panel.locator('#id_text[aria-invalid="true"]').waitFor();
    check("field has visible associated error",await field.evaluate(el=>{
      const ids=(el.getAttribute("aria-describedby")||"").split(/\s+/).filter(Boolean);
      return ids.some(id=>{const node=document.getElementById(id);return node?.getClientRects().length && node.textContent.trim();});
    }));
    check("error state directs focus to invalid field",await field.evaluate(el=>document.activeElement===el));
    check("dialog remains available for correction",await panel.isVisible());
    await page.keyboard.press("Escape");
    await page.waitForFunction(()=>window.__functionalDialogEvents.includes("hidden"));
    check("focus returned on cancellation",await trigger.evaluate(el=>document.activeElement===el));
  });
  const targets=[
    [page,"/works/?scope=all","#id_q","works"],
    [page,"/documents/","#id_q","documents"],
    [ww,"/workwear/","#id_q","workwear"],
    [superadmin,"/admin/catalogs/employee/","#searchbar","admin"],
  ];
  await functional("F732-desktop-focus-geometry",["2.4.11"],async(check,item)=>{
    item.samples=[];
    for(const [p,route,selector,name] of targets) {
      await go(p,route);
      for(const [width,height] of [[1024,768],[1366,768],[1440,900],[1920,1080]]){
        await p.setViewportSize({width,height});
        const input=p.locator(selector);
        await input.focus();
        await p.keyboard.press("Tab");
        const sample=await p.evaluate(()=>{
          const active=document.activeElement, r=active.getBoundingClientRect();
          const left=Math.max(0,r.left),right=Math.min(innerWidth,r.right),top=Math.max(0,r.top),bottom=Math.min(innerHeight,r.bottom);
          let hit=false;
          if(right>left && bottom>top) for(const x of [.15,.5,.85]) for(const y of [.15,.5,.85]){
            const el=document.elementFromPoint(left+(right-left)*x,top+(bottom-top)*y);
            if(el && (active.contains(el)||el.contains(active))) hit=true;
          }
          return {width:innerWidth,height:innerHeight,tag:active.tagName,id:active.id,
            visible:active!==document.body && hit,overflow:Math.max(0,document.documentElement.scrollWidth-document.documentElement.clientWidth)};
        });
        item.samples.push({name,...sample});
        check(name+" "+width+" next keyboard focus not wholly obscured",sample.visible);
        check(name+" "+width+" no document overflow",sample.overflow<=2);
      }
    }
  });
  await functional("F732-text-spacing",["1.4.12"],async(check,item)=>{
    item.samples=[];
    for(const [p,route,selector,name] of targets){
      await go(p,route);
      await p.addStyleTag({content:"* {line-height:1.5 !important; letter-spacing:.12em !important; word-spacing:.16em !important;} p {margin-bottom:2em !important;}"});
      const sample=await layout(p);
      item.samples.push({name,...sample});
      check(name+" text spacing override applied",await p.evaluate(()=>parseFloat(getComputedStyle(document.body).letterSpacing)>0));
      check(name+" no page overflow with text spacing",sample.overflow<=2);
      check(name+" representative search remains visible",await p.locator(selector).isVisible());
    }
  });
}
// Diagnostic viewport/text stress matrix. It is not native browser tab zoom,
// not exhaustive keyboard traversal, and does not itself assign WCAG PASS.
async function visualGeometry(page) {
  return page.evaluate(()=>{
    const off=el=>!el.getClientRects().length||getComputedStyle(el).visibility==="hidden"||
      Boolean(el.closest(".visually-hidden,[hidden],.offcanvas:not(.show),.modal:not(.show),.dropdown-menu:not(.show)"));
    const selector="a[href],button,input:not([type=hidden]),select,textarea,[role=combobox],[role=button],[tabindex]";
    const controls=[...document.querySelectorAll(selector)].filter(el=>!off(el)&&!el.disabled&&
      el.getAttribute("aria-disabled")!=="true"&&el.getAttribute("aria-hidden")!=="true"&&
      !el.closest('[aria-hidden="true"]')).map(el=>{
      const r=el.getBoundingClientRect(),labels=[...(el.labels||[])].map(label=>label.getBoundingClientRect().toJSON());
      return {id:el.id,tag:el.tagName,role:el.getAttribute("role"),name:(el.getAttribute("aria-label")||el.innerText||el.name||"").trim().slice(0,100),
        rect:r.toJSON(),labels,small:r.width>0&&r.height>0&&(r.width<24||r.height<24)};
    });
    const clipped=[...document.querySelectorAll("body *")].filter(el=>{
      if(off(el)||el.matches("svg,svg *,input,select,textarea")||!el.clientWidth||!el.clientHeight||
          !el.textContent?.trim()||el.children.length>0)return false;
      const style=getComputedStyle(el);
      return (["hidden","clip"].includes(style.overflowX)&&el.scrollWidth>el.clientWidth+2)||
        (["hidden","clip"].includes(style.overflowY)&&el.scrollHeight>el.clientHeight+2);
    }).map(el=>({tag:el.tagName,id:el.id,text:el.innerText?.trim().slice(0,160)||null,
      rect:el.getBoundingClientRect().toJSON(),scrollWidth:el.scrollWidth,clientWidth:el.clientWidth,
      scrollHeight:el.scrollHeight,clientHeight:el.clientHeight}));
    return {width:innerWidth,height:innerHeight,documentWidth:document.documentElement.scrollWidth,
      available:document.documentElement.clientWidth,controls,clipped};
  });
}
async function visualFocusSample(page) {
  return page.evaluate(()=>{
    const el=document.activeElement;
    if(!el||el===document.body)return {body:true};
    const r=el.getBoundingClientRect(),css=getComputedStyle(el);
    const left=Math.max(0,r.left),right=Math.min(innerWidth,r.right),top=Math.max(0,r.top),bottom=Math.min(innerHeight,r.bottom);
    let hits=0;
    if(right>left&&bottom>top)for(const x of [.15,.5,.85])for(const y of [.15,.5,.85]){
      const hit=document.elementFromPoint(left+(right-left)*x,top+(bottom-top)*y);
      if(hit&&(el===hit||el.contains(hit)))hits++;
    }
    return {tag:el.tagName,id:el.id,role:el.getAttribute("role"),rect:r.toJSON(),hits,
      focusVisible:el.matches(":focus-visible"),outline:css.outline,boxShadow:css.boxShadow,
      borderColor:css.borderColor,background:css.backgroundColor};
  });
}
async function visualMatrix(browser,page,ww,superadmin,w,req) {
  const anonymous=await browser.newPage({viewport,locale:"ru-RU"});
  try {
    const targets=[
      [anonymous,"login","/login/"],[page,"works","/works/?scope=all"],[page,"work-form","/works/new/"],
      [page,"documents","/documents/"],[page,"document-form","/documents/new/"],
      [page,"work-card",w],[page,"control","/control/"],
      [ww,"workwear-selection",req+"preview/"],[superadmin,"admin-employee","/admin/catalogs/employee/"],
    ];
    const modes=[
      {name:"desktop-reference",width:1280,height:1024},
      {name:"viewport-200-proxy",width:640,height:512},
      {name:"viewport-400-proxy",width:320,height:256},
      {name:"text-spacing",width:1280,height:1024,spacing:true},
      {name:"text-200-css-stress",width:1280,height:1024,textScale:true},
    ];
    for(const [p,name,route] of targets)for(const mode of modes){
      await safe("visual-"+name+"-"+mode.name,async()=>{
        await go(p,route);
        await p.setViewportSize({width:mode.width,height:mode.height});
        let textScale=null;
        if(mode.spacing)await p.addStyleTag({content:"* {line-height:1.5 !important; letter-spacing:.12em !important; word-spacing:.16em !important;} p {margin-bottom:2em !important;}"});
        if(mode.textScale)textScale=await p.evaluate(()=>{
          // Freeze original computed font-sizes before applying the 2x override.
          // This is a deliberately artificial text-only stress condition.
          const list=[...document.querySelectorAll("body,body *")].filter(el=>el instanceof HTMLElement)
            .map(el=>[el,parseFloat(getComputedStyle(el).fontSize)]).filter(([,n])=>Number.isFinite(n)&&n>0);
          for(const [el,n] of list)el.style.setProperty("font-size",2*n+"px","important");
          return {count:list.length,verified:list.filter(([el,n])=>Math.abs(parseFloat(getComputedStyle(el).fontSize)-2*n)<.1).length};
        });
        await p.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
        const geometry=await visualGeometry(p);
        const stem="wcag-visual-"+name+"-"+mode.name;
        const screenshot=stem+".png";
        await p.screenshot({path:path.join(evidence,screenshot),scale:"css"});
        const focus=[];
        for(let i=0;i<6;i++){
          await p.keyboard.press("Tab");
          focus.push(await visualFocusSample(p));
        }
        let focusScreenshot=null;
        if(mode.name==="viewport-400-proxy"||mode.spacing){
          focusScreenshot=stem+"-focus.png";
          await p.screenshot({path:path.join(evidence,focusScreenshot),scale:"css"});
        }
        report.visual.push({name,route,mode:mode.name,geometry,textScale,focus,screenshot,focusScreenshot});
        save();
      });
    }
  } finally {await anonymous.close();}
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
    await expandedFunctionalJourneys(browser,page,ww,admin,superadmin,w,req);
    await visualMatrix(browser,page,ww,superadmin,w,req);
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
      manualReview:{occurrences:report.states.reduce((n,s)=>n+s.manualReview.length,0),
        unresolvedSelectors:report.states.reduce((n,s)=>n+s.manualReview.filter(x=>x.resolution!=="UNIQUE").length,0)},
      structural:{combos:report.states.reduce((n,s)=>n+s.structural.combos.length,0),
        sidebarTables:report.states.reduce((n,s)=>n+s.structural.tables.length,0),
        accountHelp:report.states.reduce((n,s)=>n+s.structural.help.length,0),
        issues:report.states.flatMap(s=>s.structural.issues.map(issue=>({state:s.name,...issue})))},
      visual:{matrixSamples:report.visual.length,contrastStates:report.states.filter(s=>s.visualContrastScreenshot).length,
        contrastOccurrences:report.states.reduce((n,s)=>n+s.manualReview.filter(x=>x.rule==="color-contrast"&&x.contrast).length,0),
        viewportOverflowCandidates:report.visual.filter(x=>x.geometry.documentWidth>x.geometry.available+2).length,
        clippedTextCandidates:report.visual.reduce((n,x)=>n+x.geometry.clipped.length,0),
        focusHitCandidates:report.visual.reduce((n,x)=>n+x.focus.filter(f=>!f.body&&!f.hits).length,0),
        smallTargetCandidates:report.visual.reduce((n,x)=>n+x.geometry.controls.filter(c=>c.small).length,0)},
      criteria:criteria.length,functional: {total:report.functional.length,passed:report.functional.filter(x=>x.status==="PASS").length,failed:report.functional.filter(x=>x.status==="FAIL").length},conformance:"NOT_ESTABLISHED"};
    save();
    console.log("WCAG BASELINE SUMMARY",JSON.stringify(report.summary));
    assert.ok(report.states.length>=73,"Audit coverage regressed below accepted F07.2 baseline");
    assert.equal(report.summary.violations,0,"New automatic WCAG findings: "+JSON.stringify(report.summary.failedRules));
    assert.equal(report.summary.overflowStates,0,"Document overflow regressed");
    assert.equal(report.functional.length,16,"Functional journey inventory is incomplete");
    assert.equal(new Set(report.functional.map(item=>item.name)).size,16,"Duplicate functional journey ID");
    assert.equal(report.summary.functional.failed,0,"Functional accessibility checks failed");
    assert.ok(report.summary.structural.combos>=47,"Missing combobox structural coverage");
    assert.ok(report.summary.structural.sidebarTables>=132,"Missing sidebar table coverage");
    assert.equal(report.summary.structural.accountHelp,2,"Missing account help coverage");
    assert.equal(report.summary.structural.issues.length,0,"Structural accessibility issues: "+JSON.stringify(report.summary.structural.issues));
    assert.equal(report.visual.length,45,"Visual matrix coverage incomplete");
    assert.equal(new Set(report.visual.map(x=>x.name+":"+x.mode)).size,45,"Duplicate visual matrix sample");
    assert.ok(report.summary.visual.contrastStates>=59,"Contrast state coverage regressed");
    assert.ok(report.summary.visual.contrastOccurrences>=463,"Contrast node evidence incomplete");
    assert.ok(report.visual.filter(x=>x.mode==="text-200-css-stress").every(x=>x.textScale.count>0&&x.textScale.count===x.textScale.verified),"Text stress override incomplete");
    assert.equal(report.gaps.length,0,"WCAG audit contains incomplete states: "+JSON.stringify(report.gaps));
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
