(() => {
  const parse = (value, fallback) => { try { return JSON.parse(value || "null") ?? fallback; } catch { return fallback; } };
  function leaf(form) {
    const op = form.elements.operation_kind;
    const root = form.elements.direction;
    return parse(op?.dataset.cardCodes, {})[op?.value] || parse(root?.dataset.cardCodes, {})[root?.value] || "";
  }
  function policy(form) {
    const code = leaf(form);
    for (const el of form.querySelectorAll("[data-card-policy], [data-card-leaf]")) {
      const allowed = parse(el.dataset.cardPolicy, {})[code] || [];
      const visible = el.dataset.cardLeaf ? el.dataset.cardLeaf === code : allowed.length > 0;
      const wrapper = el.closest(".form-field");
      const hasValue = el.multiple ? Array.from(el.selectedOptions).some(opt => opt.value) : !!el.value;
      if (wrapper) wrapper.hidden = !visible && !hasValue;
      if (wrapper) {
        const incompatible = (!visible && hasValue) || (el.dataset.cardPolicy && Array.from(el.selectedOptions || []).some(opt => opt.value && !allowed.includes(opt.value)));
        let warning = wrapper.querySelector("[data-card-incompatible]");
        if (incompatible && !warning) {
          warning = document.createElement("div");
          warning.dataset.cardIncompatible = "1";
          warning.className = "text-danger small";
          warning.textContent = "Значение не относится к новой категории. Снимите выбор перед сохранением.";
          wrapper.append(warning);
        }
        if (warning) warning.hidden = !incompatible;
      }
      for (const option of el.options || []) {
        if (el.dataset.cardPolicy && option.value) {
          option.hidden = !allowed.includes(option.value) && !option.selected;
          option.disabled = option.hidden;
        }
      }
    }
  }
  // A single leaf selector mirrors the canonical pair; the server still validates both.
  function groupedCategory(form) {
    const direction = form.elements.direction;
    const operation = form.elements.operation_kind;
    if (!form.elements.card_present || !direction || !operation ||
        form.dataset.cardGrouped || !direction.dataset.directDirections) return;
    const rootField = direction.closest(".form-field");
    const childField = operation.closest(".form-field");
    if (!rootField || !childField || direction.getAttribute("aria-invalid") ||
        operation.getAttribute("aria-invalid")) return;
    const parents = parse(operation.dataset.classificationParents, {});
    const direct = parse(direction.dataset.directDirections, []).map(String);
    const grouped = document.createElement("select");
    grouped.className = "form-select"; grouped.id = direction.id + "_leaf"; grouped.dataset.searchableSelect = "always";
    grouped.add(new Option("Выберите категорию", ""));
    for (const root of direction.options) {
      if (!root.value) continue;
      if (direct.includes(root.value)) grouped.add(new Option(root.textContent, root.value + ":"));
      else {
        const group = document.createElement("optgroup"); group.label = root.textContent;
        for (const op of operation.options) {
          if (op.value && String(parents[op.value]) === root.value)
            group.append(new Option(op.textContent, root.value + ":" + op.value));
        }
        if (group.childNodes.length) grouped.append(group);
      }
    }
    const initial = direction.value ? direction.value + ":" + operation.value : "";
    grouped.value = initial;
    if (initial && grouped.value !== initial) return;
    form.dataset.cardGrouped = "1";
    grouped.required = true; direction.required = false; operation.required = false;
    const wrapper = document.createElement("div"); wrapper.className = "form-field col-12";
    const label = document.createElement("label"); label.className = "form-label"; label.htmlFor = grouped.id; label.textContent = "Категория *";
    wrapper.append(label, grouped);
    rootField.before(wrapper);
    rootField.classList.add("d-none"); childField.classList.add("d-none");
    document.dispatchEvent(new CustomEvent("veqta:enhance-select", {detail: grouped}));
    grouped.addEventListener("change", () => {
      const [root, child = ""] = grouped.value.split(":");
      if (direction.tomselect) direction.tomselect.setValue(root, true);
      else direction.value = root;
      direction.dispatchEvent(new Event("change", {bubbles:true}));
      if (operation.tomselect) operation.tomselect.setValue(child, true);
      else operation.value = child;
      operation.dispatchEvent(new Event("change", {bubbles:true}));
      policy(form);
    });
  }
  function initialize(input) {
    if (input.dataset.initialized) return;
    input.dataset.initialized = "1";
    const collection = input.dataset.cardAddress;
    const documentCard = input.dataset.cardDocument === "1";
    let rows = parse(input.value, []);
    const labels = parse(input.dataset.cardLabels, {});
    const panel = document.createElement("div");
    panel.className = "form-field col-12";
    const heading = document.createElement("label");
    heading.className="form-label";
    heading.textContent=collection==="employees"?"Сотрудники":"Техника";
    const search = document.createElement("input");
    search.type="search"; search.className="form-control"; search.placeholder="Поиск по имени или номеру";
    heading.htmlFor=input.id+"_search"; search.id=heading.htmlFor;
    const options=document.createElement("div");
    const selected=document.createElement("div");
    const save=()=>{input.value=JSON.stringify(rows);input.dataset.cardLabels=JSON.stringify(labels);};
    function redraw() {
      selected.replaceChildren();
      for (const row of rows) {
        const block=document.createElement("div"); block.className="border-bottom py-2";
        const title=document.createElement("span"); title.textContent=labels[row.object_id] || ("№ "+row.object_id);
        const remove=document.createElement("button"); remove.type="button";remove.className="btn btn-sm btn-outline-secondary ms-2";remove.textContent="Убрать";
        remove.onclick=()=>{rows=rows.filter(item=>item!==row);save();redraw();};
        block.append(title,remove);
        if (documentCard && row.origin) {
          const label = document.createElement("label"); label.className = "d-block small mt-1";
          const check = document.createElement("input"); check.type = "checkbox"; check.className = "form-check-input me-2"; check.checked = row.origin === "confirmed";
          check.onchange = () => {
            row.origin = check.checked ? "confirmed" : "context";
            if (!check.checked) for (const item of row.subjects) item.origin = "context";
            save(); redraw();
          };
          label.append(check, "Подтверждаю, что документ относится к объекту"); block.append(label);
        }

        const choices=document.createElement("select");choices.multiple=true;choices.className="form-select mt-2";choices.setAttribute("aria-label","Предметы объекта");
        for (const option of input.form.elements.card_subjects?.options || []) {
          if (!option.selected && !row.subjects.some(item => item.code === option.value)) continue;
          const node=new Option(option.textContent,option.value);node.selected=row.subjects.some(s=>s.code===option.value);choices.add(node);
        }
        choices.onchange=()=>{row.subjects=Array.from(choices.selectedOptions).map(opt=>row.subjects.find(item=>item.code===opt.value)||{code:opt.value});save();redraw();};
        block.append(choices);
        for (const [key,label] of [["period_start","Период с"],["period_end","Период по"]]) {
          const date=document.createElement("input");date.type="date";date.className="form-control mt-1";date.value=row[key]||"";date.setAttribute("aria-label",label);date.onchange=()=>{row[key]=date.value||null;save();};block.append(date);
        }
        const history = document.createElement("details");
        const summary = document.createElement("summary"); summary.className = "small mt-2"; summary.textContent = "Историческая принадлежность";
        history.append(summary);
        if (row.affiliation_on) history.open = true;
        for (const [key, source, caption] of [["organization_at_id", "organizations", "Организация на дату"], ["department_at_id", "departments", "Подразделение на дату"]]) {
          const label = document.createElement("label"); label.className = "d-block small mt-1"; label.textContent = caption;
          const select = document.createElement("select"); select.className = "form-select";
          select.add(new Option("— не подтверждено —", ""));
          for (const option of input.form.elements[source]?.options || []) {
            if (option.value) select.add(new Option(option.textContent, option.value));
          }
          if (row[key] && !Array.from(select.options).some(opt => opt.value === String(row[key])))
            select.add(new Option("Сохранённое значение № " + row[key], String(row[key])));
          select.value = row[key] || "";
          select.onchange = () => {row[key] = select.value ? Number(select.value) : null; save();};
          label.append(select); history.append(label);
        }
        const affiliation = document.createElement("label"); affiliation.className = "d-block small mt-1"; affiliation.textContent = "Дата принадлежности";
        const historicalDate = document.createElement("input"); historicalDate.type = "date"; historicalDate.className = "form-control"; historicalDate.value = row.affiliation_on || "";
        historicalDate.onchange = () => {row.affiliation_on = historicalDate.value || null; save();};
        affiliation.append(historicalDate); history.append(affiliation); block.append(history);
        for (const item of row.subjects) {
          const mapping = document.createElement("div");
          mapping.className = "row g-2 align-items-end mt-1";
          const text = document.createElement("div"); text.className = "col-4 small";
          text.textContent = Array.from(input.form.elements.card_subjects?.options || []).find(opt => opt.value === item.code)?.textContent || item.code;
          mapping.append(text);
          for (const [key, caption] of [["period_start", "Предмет с"], ["period_end", "Предмет по"]]) {
            const cell = document.createElement("div"); cell.className = "col-4";
            const label = document.createElement("label"); label.className = "small"; label.textContent = caption;
            const date = document.createElement("input"); date.type = "date"; date.className = "form-control"; date.value = item[key] || "";
            date.onchange = () => {item[key] = date.value || null; save();};
            label.append(date); cell.append(label); mapping.append(cell);
          }
          if (documentCard && item.origin) {
            const confirmation = document.createElement("label"); confirmation.className = "col-12 small";
            const check = document.createElement("input"); check.type = "checkbox"; check.className = "form-check-input me-2";
            check.checked = item.origin === "confirmed"; check.disabled = row.origin === "context";
            check.onchange = () => {item.origin = check.checked ? "confirmed" : "context"; save();};
            confirmation.append(check, "Подтверждаю предмет для этого объекта"); mapping.append(confirmation);
          }
          block.append(mapping);
        }
        selected.append(block);
      }
    }
    let sequence=0;
    search.oninput=async()=>{
      const seq=++sequence;
      options.replaceChildren();
      if(search.value.trim().length<2)return;
      try {
        const response=await fetch("/catalogs/card-options/"+collection+"/?q="+encodeURIComponent(search.value));
        if(!response.ok || seq!==sequence)return;
        const value=await response.json();
        for(const item of value.results) {
          const button=document.createElement("button");button.type="button";button.className="btn btn-sm btn-outline-secondary d-block my-1";button.textContent=item.label;
          button.onclick=()=>{if(!rows.some(row=>row.object_id===item.id)){labels[item.id]=item.label;rows.push({object_id:item.id,subjects:[]});save();redraw();}options.replaceChildren();search.value="";};
          options.append(button);
        }
      } catch { options.textContent="Поиск недоступен"; }
    };
    input.form.elements.card_subjects?.addEventListener("change",redraw);
    panel.append(heading,search,options,selected);
    const target = input.form.elements.organizations?.closest(".form-field");
    if (target) target.before(panel);
    else input.after(panel);
    redraw();
  }
  function registryPicker(input) {
    if (input.dataset.cardFilterInitialized) return;
    input.dataset.cardFilterInitialized = "1";
    const panel = document.createElement("div");
    const search = document.createElement("input");
    search.type = "search"; search.className = "form-control";
    search.placeholder = "Поиск по имени или номеру";
    search.id = input.id + "_name";
    const label = input.form.querySelector('label[for="' + input.id + '"]');
    if (label) label.htmlFor = search.id;
    const selected = document.createElement("div"); selected.className = "small";
    const clear = document.createElement("button"); clear.type = "button"; clear.className = "btn btn-text btn-sm";
    clear.textContent = "Снять выбор";
    const options = document.createElement("div");
    const set = (id, text) => {
      input.value = id; selected.textContent = text || ""; clear.hidden = !id;
      options.replaceChildren(); search.value = "";
    };
    clear.onclick = () => set("", "");
    set(input.value, input.dataset.cardSelectedLabel || (input.value ? "№ " + input.value : ""));
    let sequence = 0;
    search.oninput = async () => {
      const seq = ++sequence; options.replaceChildren();
      if (search.value.trim().length < 2) return;
      try {
        const response = await fetch("/catalogs/card-options/" + input.dataset.cardFilter + "/?q=" + encodeURIComponent(search.value));
        if (!response.ok || seq !== sequence) return;
        const result = await response.json();
        for (const item of result.results) {
          const button = document.createElement("button"); button.type = "button";
          button.className = "btn btn-outline-secondary btn-sm d-block my-1"; button.textContent = item.label;
          button.onclick = () => set(item.id, item.label);
          options.append(button);
        }
      } catch { options.textContent = "Поиск недоступен"; }
    };
    panel.append(search, selected, clear, options);
    input.hidden = true; input.after(panel);
  }
  function inlineSubset(input) {
    if (input.dataset.subsetInitialized) return;
    input.dataset.subsetInitialized = "1";
    const panel = document.createElement("details");
    panel.className = "mt-2";
    const summary = document.createElement("summary");
    summary.textContent = "К кому относится документ";
    const body = document.createElement("div");
    const note = document.createElement("p");
    note.className = "small text-body-secondary mt-2";
    note.textContent = "Без уточнения наследуется общий контекст. При выборе подтвердите только объекты и предметы, к которым относится файл.";
    const enable = document.createElement("input");
    enable.type = "checkbox"; enable.className = "form-check-input me-2";
    const label = document.createElement("label");
    label.append(enable, "Уточнить адресность документа");
    const rows = document.createElement("div");
    let selected = parse(input.value, null);
    enable.checked = selected !== null;
    function source() {
      const snapshot = parse(input.dataset.inlineContext, {});
      for (const collection of ["employees", "equipment"]) {
        const parent = input.form.querySelector('[data-card-address="'+collection+'"]');
        if (parent) {
          const labels = parse(parent.dataset.cardLabels, {});
          snapshot[collection] = parse(parent.value, []).map(row => ({...row, label: labels[row.object_id]}));
        }
      }
      return snapshot;
    }
    function save() { input.value = enable.checked ? JSON.stringify(selected) : ""; input.dispatchEvent(new Event("input", {bubbles:true})); }
    function redraw() {
      rows.replaceChildren(); rows.hidden = !enable.checked;
      if (!enable.checked) return;
      const choices = source();
      const subjectLabels = parse(input.dataset.inlineSubjects, {});
      const parentSubjects = input.form.elements.card_subjects;
      if (parentSubjects) for (const opt of parentSubjects.options) subjectLabels[opt.value] = opt.textContent;
      for (const collection of ["employees","equipment"]) {
        for (const row of choices[collection] || []) {
          const block = document.createElement("div"); block.className = "border-bottom py-1";
          const checkbox = document.createElement("input"); checkbox.type = "checkbox"; checkbox.className = "form-check-input me-2";
          const item = selected[collection].find(x => x.object_id === row.object_id);
          checkbox.checked = !!item;
          const name = document.createElement("label"); name.append(checkbox, row.label || ("№ "+row.object_id)); block.append(name);
          checkbox.onchange = () => {
            selected[collection] = selected[collection].filter(x => x.object_id !== row.object_id);
            if (checkbox.checked) selected[collection].push({object_id:row.object_id,subjects:[]});
            save(); redraw();
          };
          if (item) for (const mapping of row.subjects || []) {
            const sub = document.createElement("input"); sub.type = "checkbox"; sub.className = "form-check-input me-2";
            sub.checked = item.subjects.includes(mapping.code);
            sub.onchange = () => { item.subjects = item.subjects.filter(code => code !== mapping.code); if (sub.checked) item.subjects.push(mapping.code); save(); };
            const text = document.createElement("label"); text.className = "d-block small ms-4";
            text.append(sub, subjectLabels[mapping.code] || mapping.code); block.append(text);
          }
          rows.append(block);
        }
      }
    }
    enable.onchange = () => { if (enable.checked && !selected) selected = {employees:[],equipment:[]}; save(); redraw(); };
    input.addEventListener("change", () => { if (!input.value) { selected=null; enable.checked=false; redraw(); } });
    panel.addEventListener("toggle", redraw);
    body.append(note,label,rows);panel.append(summary,body);
    // Hidden fields precede Bootstrap's negative-margin row. Put the visible
    // address control inside that row so the next row cannot cover its hit area.
    const grid = input.parentElement.querySelector(":scope > .row.g-3, :scope > .row.g-2");
    if (grid) {
      const wrapper = document.createElement("div"); wrapper.className = "col-12 form-field";
      wrapper.append(panel); grid.append(wrapper);
    } else input.after(panel);
    if (selected) panel.open = true;
    else input.value = ""; // JSONField renders null before a file is selected.
    redraw();
  }
  function init(root) {
    root.querySelectorAll("[data-card-address]").forEach(initialize);
    root.querySelectorAll("[data-card-filter]").forEach(registryPicker);
    root.querySelectorAll("[data-inline-subset]").forEach(inlineSubset);
    root.querySelectorAll("form").forEach(form=>{groupedCategory(form);policy(form);});
  }
  document.addEventListener("DOMContentLoaded",()=>init(document));
  document.addEventListener("htmx:after:swap",()=>init(document));
  document.addEventListener("change",event=>{if(event.target.form && (["direction","operation_kind"].includes(event.target.name) || event.target.dataset.cardPolicy || event.target.dataset.cardLeaf))policy(event.target.form);});
})();
