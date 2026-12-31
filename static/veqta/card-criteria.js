(() => {
  const parse = (value, fallback) => { try { return JSON.parse(value || "null") ?? fallback; } catch { return fallback; } };
  const elements = (root, selector) => [
    ...(root.matches?.(selector) ? [root] : []),
    ...root.querySelectorAll(selector),
  ];
  function enhance(select) {
    select.dataset.searchableSelect = "always";
    document.dispatchEvent(new CustomEvent("veqta:enhance-select", {detail: select}));
  }
  function catalogPicker(id, collection, endpoint, multiple) {
    const select = document.createElement("select");
    select.id = id;
    select.className = "form-select";
    select.multiple = multiple;
    select.dataset.remoteCatalog = collection;
    select.dataset.cardSearchUrl = endpoint;
    if (!multiple) select.add(new Option("Все", ""));
    return select;
  }
  function leaf(form) {
    const op = form.elements.operation_kind;
    const root = form.elements.direction;
    return parse(op?.dataset.cardCodes, {})[op?.value] || parse(root?.dataset.cardCodes, {})[root?.value] || "";
  }
  function policy(form) {
    const code = leaf(form);
    for (const panel of form.querySelectorAll("[data-address-panel]")) {
      const input = form.elements["card_" + panel.dataset.addressPanel];
      const retained = parse(input?.value, []).length > 0;
      const forbidden = parse(input?.dataset.cardForbidden, []).includes(code);
      panel.hidden = (!code || forbidden) && !retained;
      panel.querySelector("[data-address-invalid]").hidden = !forbidden || !retained;
      const employeePrimary = ["timesheet_operations", "personnel_operations", "employee_requests", "mstroi_support"].includes(code);
      const equipmentPrimary = ["operational_accounting", "routes_norms", "passages_shipments", "gate_support"].includes(code);
      const optional = panel.dataset.addressPanel === "employees" ? equipmentPrimary : employeePrimary;
      const opened = !optional || retained || panel.dataset.addressExpanded === code;
      panel.querySelector("[data-address-fields]").hidden = !opened;
      panel.querySelector("[data-address-expand]").hidden = opened;
    }
    const objectGroup = form.querySelector('[data-card-group="objects"]');
    if (objectGroup) objectGroup.hidden = !Array.from(objectGroup.querySelectorAll("[data-address-panel]")).some(panel => !panel.hidden);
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
          // Сохраняем полный штатный справочник для проверки и подписей адресов;
          // Tom Select показывает только совместимые и ранее выбранные варианты.
          const control = el.tomselect;
          if (control) {
            if (option.hidden && control.options[option.value]) {
              control.removeOption(option.value, true);
            } else if (!option.hidden && !control.options[option.value]) {
              control.addOption({value: option.value, text: option.textContent, $option: option});
            }
          }
        }
      }
      el.tomselect?.refreshOptions(false);
    }
  }
  // Поле конечной категории отражает каноническую пару; сервер проверяет оба значения.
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
    const wrapper = document.createElement("div"); wrapper.className = "form-field col-md-6";
    const label = document.createElement("label"); label.className = "form-label"; label.htmlFor = grouped.id; label.textContent = "Категория *";
    wrapper.append(label, grouped);
    rootField.before(wrapper);
    rootField.classList.add("d-none"); childField.classList.add("d-none");
    // Виджет есть только у видимого поля; сервер получает штатную пару полей.
    for (const select of [direction, operation]) {
      select.tomselect?.destroy();
      delete select.dataset.searchableSelect;
    }
    enhance(grouped);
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
  function initializeAddressPanel(input) {
    if (input.dataset.initialized) return;
    input.dataset.initialized = "1";
    const collection = input.dataset.cardAddress;
    const documentCard = input.dataset.cardDocument === "1";
    let rows = parse(input.value, []);
    const labels = parse(input.dataset.cardLabels, {});
    const panel = document.createElement("div");
    panel.className = "form-field col-md-6";
    panel.dataset.addressPanel = collection;
    const warning = document.createElement("div");
    warning.className = "text-danger small";
    warning.dataset.addressInvalid = "1";
    warning.textContent = "Адресность не разрешена для этой категории. Снимите выбор.";
    warning.hidden = true;
    const heading = document.createElement("label");
    heading.className = "form-label";
    heading.textContent = collection === "employees" ? "Сотрудники" : "Техника";
    const search = catalogPicker(input.id + "_search", collection, input.dataset.cardSearchUrl, true);
    heading.htmlFor = search.id;
    for (const row of rows) search.add(new Option(labels[row.object_id] || ("№ " + row.object_id), String(row.object_id), true, true));
    const details = document.createElement("details");
    details.className = "mt-2";
    const summary = document.createElement("summary");
    summary.className = "text-primary small";
    const selected = document.createElement("div");
    selected.className = "mt-2";
    details.append(summary, selected);
    const apply = input.form.querySelector("[data-apply-common]");
    const globalSubjects = () => [...(input.form.elements.card_subjects?.selectedOptions || [])].filter(option => option.value);
    const globalPeriod = () => [input.form.elements.period_start?.value || null, input.form.elements.period_end?.value || null];
    const mapping = (code, row) => {
      const item = {code};
      if (documentCard) {
        const inherited = [...input.form.querySelectorAll('[name="card_confirm_subjects"]')].find(check => check.value === code);
        item.origin = row.origin === "context" || (inherited && !inherited.checked) ? "context" : "confirmed";
      }
      return item;
    };
    // Скрытое поле отправляет данные; подписи нужны только для отображения.
    function save() {
      input.value = JSON.stringify(rows);
      input.dataset.cardLabels = JSON.stringify(labels);
    }
    const canApplyToRow = row => !row.subjects.length && !!row.period_start === !!row.period_end;
    function updateSummary() {
      const count = rows.reduce((total, row) => total + row.subjects.length, 0);
      details.hidden = !rows.length;
      summary.textContent = count ? "Уточнить по объектам · связей: " + count : "Уточнить по объектам";
      const [start, end] = globalPeriod();
      panel.dataset.canApply = String(Boolean(
        globalSubjects().length && rows.some(canApplyToRow) && !!start === !!end
      ));
      if (apply) apply.hidden = !input.form.querySelector('[data-can-apply="true"]');
    }
    const openHistory = new Set();
    function redraw() {
      for (const history of selected.querySelectorAll("[data-address-history]")) {
        if (history.open) openHistory.add(history.dataset.addressHistory);
        else openHistory.delete(history.dataset.addressHistory);
      }
      for (const id of openHistory) {
        if (!rows.some(row => String(row.object_id) === id)) openHistory.delete(id);
      }
      selected.querySelectorAll("select").forEach(select => select.tomselect?.destroy());
      selected.replaceChildren();
      updateSummary();
      if (!details.open) return;
      for (const row of rows) {
        const block = document.createElement("div");
        block.className = "border-bottom py-2";
        const title = document.createElement("span");
        title.textContent = labels[row.object_id] || ("№ " + row.object_id);
        title.id = input.id + "_" + row.object_id + "_label";
        block.setAttribute("role", "group");
        block.setAttribute("aria-labelledby", title.id);
        block.append(title);
        if (documentCard && row.origin) {
          const label = document.createElement("label");
          label.className = "d-block small mt-1";
          const check = document.createElement("input");
          check.type = "checkbox";
          check.className = "form-check-input me-2";
          check.checked = row.origin === "confirmed";
          check.onchange = () => {
            row.origin = check.checked ? "confirmed" : "context";
            if (!check.checked) for (const item of row.subjects) item.origin = "context";
            save();
            drawMappings();
          };
          label.append(check, "Подтверждаю, что документ относится к объекту");
          block.append(label);
        }

        const choices = document.createElement("select");
        choices.multiple = true;
        choices.className = "form-select mt-2";
        choices.setAttribute("aria-label", "Предметы объекта");
        for (const option of input.form.elements.card_subjects?.options || []) {
          if (!option.selected && !row.subjects.some(item => item.code === option.value)) continue;
          const node = new Option(option.textContent, option.value);
          node.selected = row.subjects.some(subject => subject.code === option.value);
          choices.add(node);
        }
        choices.onchange = () => {
          row.subjects = Array.from(choices.selectedOptions).map(opt => row.subjects.find(item => item.code === opt.value) || mapping(opt.value, row));
          save();
          drawMappings();
          updateSummary();
        };
        block.append(choices);
        const dates = document.createElement("div");
        dates.className = "row g-2 mt-1";
        for (const [key,caption] of [["period_start","Период объекта с"],["period_end","Период объекта по"]]) {
          const cell = document.createElement("div");
          cell.className = "col-6";
          const label = document.createElement("label");
          label.className = "small d-block";
          label.textContent = caption;
          const date = document.createElement("input");
          date.type = "date";
          date.className = "form-control";
          date.value = row[key] || "";
          date.onchange = () => {
            row[key] = date.value || null;
            save();
            updateSummary();
          };
          label.append(date);
          cell.append(label);
          dates.append(cell);
        }
        block.append(dates);
        const history = document.createElement("details");
        history.dataset.addressHistory = String(row.object_id);
        history.open = openHistory.has(history.dataset.addressHistory);
        const summary = document.createElement("summary");
        summary.className = "small mt-2";
        summary.textContent = "Историческая принадлежность";
        history.append(summary);
        if (row.affiliation_on) summary.textContent += " · " + row.affiliation_on;
        for (const [key, source, caption] of [["organization_at_id", "organizations", "Организация на дату"], ["department_at_id", "departments", "Подразделение на дату"]]) {
          const label = document.createElement("label");
          label.className = "d-block small mt-1";
          label.textContent = caption;
          const select = document.createElement("select");
          select.className = "form-select";
          select.id = input.id + "_" + row.object_id + "_" + key;
          label.htmlFor = select.id;
          select.add(new Option("— не подтверждено —", ""));
          for (const option of input.form.elements[source]?.options || []) {
            if (option.value) select.add(new Option(option.textContent, option.value));
          }
          if (row[key] && !Array.from(select.options).some(opt => opt.value === String(row[key])))
            select.add(new Option("Сохранённое значение № " + row[key], String(row[key])));
          select.value = row[key] || "";
          select.onchange = () => {row[key] = select.value ? Number(select.value) : null; save();};
          label.append(select);
          history.append(label);
        }
        const affiliation = document.createElement("label");
        affiliation.className = "d-block small mt-1";
        affiliation.textContent = "Дата принадлежности";
        const historicalDate = document.createElement("input");
        historicalDate.type = "date";
        historicalDate.className = "form-control";
        historicalDate.value = row.affiliation_on || "";
        historicalDate.onchange = () => {row.affiliation_on = historicalDate.value || null; save();};
        affiliation.append(historicalDate);
        history.append(affiliation);
        block.append(history);
        const mappings = document.createElement("div");
        function drawMappings() {
          mappings.replaceChildren();
          for (const item of row.subjects) {
            const mapping = document.createElement("div");
            mapping.className = "row g-2 align-items-end mt-1";
            const text = document.createElement("div");
            text.className = "col-4 small";
            text.textContent = Array.from(input.form.elements.card_subjects?.options || []).find(opt => opt.value === item.code)?.textContent || item.code;
            mapping.append(text);
            for (const [key, caption] of [["period_start", "Предмет с"], ["period_end", "Предмет по"]]) {
              const cell = document.createElement("div");
              cell.className = "col-4";
              const label = document.createElement("label");
              label.className = "small";
              label.textContent = caption;
              const date = document.createElement("input");
              date.type = "date";
              date.className = "form-control";
              date.value = item[key] || "";
              date.onchange = () => {item[key] = date.value || null; save();};
              label.append(date);
              cell.append(label);
              mapping.append(cell);
            }
            if (documentCard && item.origin) {
              const confirmation = document.createElement("label");
              confirmation.className = "col-12 small";
              const check = document.createElement("input");
              check.type = "checkbox";
              check.className = "form-check-input me-2";
              check.checked = item.origin === "confirmed";
              check.disabled = row.origin === "context";
              check.onchange = () => {item.origin = check.checked ? "confirmed" : "context"; save();};
              confirmation.append(check, "Подтверждаю предмет для этого объекта");
              mapping.append(confirmation);
            }
            mappings.append(mapping);
          }
        }
        drawMappings();
        block.append(mappings);
        selected.append(block);
        block.querySelectorAll("select").forEach(enhance);
      }
    }
    search.addEventListener("change", () => {
      const chosen = Array.from(search.selectedOptions);
      rows = chosen.map(option => {
        const id = Number(option.value);
        labels[id] = option.textContent;
        return rows.find(row => row.object_id === id) || {object_id: id, subjects: [], ...(documentCard ? {origin: "confirmed"} : {})};
      });
      save();
      redraw();
      policy(input.form);
    });
    input.form.elements.card_subjects?.addEventListener("change", redraw);
    // Смена периода обновляет доступность действия без пересоздания виджетов.
    for (const name of ["period_start", "period_end"]) {
      input.form.elements[name]?.addEventListener("change", updateSummary);
    }
    apply?.addEventListener("click", () => {
      if (panel.dataset.canApply !== "true") return;
      const [start, end] = globalPeriod();
      if (!!start !== !!end) return;
      for (const row of rows.filter(canApplyToRow)) {
        row.subjects = globalSubjects().map(option => ({
          ...mapping(option.value, row),
          period_start: row.period_start || start, period_end: row.period_end || end,
        }));
        if (!row.period_start && !row.period_end) {
          row.period_start = start;
          row.period_end = end;
        }
      }
      save();
      redraw();
      if (apply.hidden) summary.focus({preventScroll:true});
    });
    const expand = document.createElement("button");
    expand.type = "button";
    expand.className = "btn btn-sm btn-outline-secondary";
    expand.dataset.addressExpand = "1";
    expand.textContent = collection === "employees" ? "Добавить сотрудников" : "Добавить технику";
    expand.addEventListener("click", () => {
      panel.dataset.addressExpanded = leaf(input.form);
      policy(input.form);
      search.tomselect?.open();
    });
    const fields = document.createElement("div");
    fields.dataset.addressFields = "1";
    fields.append(heading,search,warning,details);
    panel.append(expand,fields);
    details.addEventListener("toggle", redraw);
    if (rows.length && input.form.querySelector(".alert-danger")) details.open = true;
    const target = input.form.querySelector("[data-card-objects]");
    if (target) target.append(panel);
    else input.after(panel);
    enhance(search);
    redraw();
  }
  function registryPicker(input) {
    if (input.dataset.cardFilterInitialized) return;
    input.dataset.cardFilterInitialized = "1";
    const search = catalogPicker(input.id + "_name", input.dataset.cardFilter, input.dataset.cardSearchUrl, false);
    search.dataset.remoteHistory = "1";
    const label = input.form.querySelector('label[for="' + input.id + '"]');
    if (label) label.htmlFor = search.id;
    if (input.value) search.add(new Option(input.dataset.cardSelectedLabel || ("№ " + input.value), input.value, true, true));
    search.addEventListener("change", () => {
      input.value = search.value;
      input.dispatchEvent(new Event("change", {bubbles: true}));
    });
    input.hidden = true;
    input.after(search);
    enhance(search);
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
    // Скрытые поля идут перед строкой Bootstrap с отрицательными отступами.
    // Помещаем видимое поле адреса в эту строку, чтобы следующая не перекрыла его.
    const grid = input.parentElement.querySelector(":scope > .row.g-3, :scope > .row.g-2");
    if (grid) {
      const wrapper = document.createElement("div"); wrapper.className = "col-12 form-field";
      wrapper.append(panel); grid.append(wrapper);
    } else input.after(panel);
    if (selected) panel.open = true;
    else input.value = ""; // Пока файл не выбран, JSONField выводит null.
    redraw();
  }
  function init(root) {
    const addresses = elements(root, "[data-card-address]");
    const filters = elements(root, "[data-card-filter]");
    const subsets = elements(root, "[data-inline-subset]");
    addresses.forEach(initializeAddressPanel);
    filters.forEach(registryPicker);
    subsets.forEach(inlineSubset);
    const forms = new Set(elements(root, "form"));
    const related = elements(root, "[data-card-address],[data-card-filter],[data-inline-subset],[data-card-policy],[data-card-leaf],[data-classification-parents],[data-direct-directions]");
    for (const control of related) if (control.form) forms.add(control.form);
    for (const form of forms) {
      groupedCategory(form);
      policy(form);
    }
  }
  document.addEventListener("DOMContentLoaded",()=>init(document));
  document.addEventListener("htmx:after:settle", event => {
    for (const root of event.detail.newContent || []) {
      if (root instanceof Element && root.isConnected) init(root);
    }
  });
  document.addEventListener("change",event=>{if(event.target.form && (["direction","operation_kind"].includes(event.target.name) || event.target.dataset.cardPolicy || event.target.dataset.cardLeaf))policy(event.target.form);});
})();
