/* Работа с выбором, без клиентской модели заявки и без синхронизации её состава. */
(() => {
  // Состояние интерфейса, не клиентская модель состава заявки.
  let version = 0;
  const requests = new WeakMap();
  const details = new Map();
  const preview = () => document.getElementById("workwear-preview");
  const hasPeople = form => form.elements.employee_ids.value || form.elements.paste.value.trim() || form.elements.group.checked;
  const current = ctx => requests.get(ctx) === version;
  function rememberDetails(target) {
    for (const section of target.querySelectorAll("details[data-preview-section]")) {
      details.set(section.dataset.previewSection, section.open);
    }
  }
  function pending(target, busy) {
    target.inert = busy;
    target.classList.toggle("opacity-50", busy);
    target.setAttribute("aria-busy", String(busy));
    // Даже до отправки отложенного запроса старое подтверждение недоступно.
    if (busy) target.querySelectorAll('button[type="submit"]').forEach(button => button.disabled = true);
  }
  function emptyPreview(target, form) {
    details.clear();
    const empty = document.getElementById("workwear-empty-preview");
    target.replaceChildren(empty.content.cloneNode(true));
    pending(target, false);
    form.querySelector("[data-preview-people]").textContent = "0";
  }
  // Не блокируем форму подбора: пользователь продолжает выбирать СИЗ и сотрудников.
  // Старый результат остаётся на экране, но недоступен до актуального ответа.
  function schedulePreview(form) {
    const target = preview();
    if (!form || !target) return;
    version++;
    rememberDetails(target);
    if (window.htmx) form.querySelector("[data-preview-retry]")?.classList.add("d-none");
    if (hasPeople(form)) {
      pending(target, true);
      form.querySelector("[data-preview-people]").textContent = "—";
      form.dispatchEvent(new CustomEvent("workwear-preview"));
    } else {
      emptyPreview(target, form);
    }
  }
  document.addEventListener("htmx:before:request", event => {
    const ctx = event.detail.ctx;
    const form = ctx?.sourceElement?.closest("form[data-workwear-selection]");
    if (!form || ctx.target?.id !== "workwear-preview") return;
    // Отложенный запрос может сработать после полной очистки подбора.
    if (!hasPeople(form)) {
      event.preventDefault();
      return;
    }
    requests.set(ctx, version);
    rememberDetails(ctx.target);
    pending(ctx.target, true);
  });
  document.addEventListener("htmx:before:swap", event => {
    const ctx = event.detail.ctx;
    // Защита и от ответа в интервале debounce до начала следующего запроса.
    if (ctx?.target?.id === "workwear-preview" && !current(ctx)) event.preventDefault();
  });
  for (const name of ["htmx:error", "htmx:response:error"]) {
    document.addEventListener(name, event => {
      const ctx = event.detail.ctx;
      if (ctx?.target?.id !== "workwear-preview" || !current(ctx)) return;
      const target = preview();
      if (!target) return;
      const alert = document.createElement("div");
      alert.className = "alert alert-danger mt-2 mb-0";
      alert.setAttribute("role", "alert");
      alert.textContent = "Проверка не выполнена. Повторите подбор.";
      target.replaceChildren(alert);
      pending(target, false);
      document.querySelector("[data-preview-retry]")?.classList.remove("d-none");
    });
  }
  document.addEventListener("change", event => {
    const form = event.target.closest("form[data-workwear-selection]");
    if (form && ["items", "group", "position", "department"].includes(event.target.name)) schedulePreview(form);
  });
  // При редактировании вставленного списка нельзя подтвердить старый результат.
  document.addEventListener("input", event => {
    if (event.target.matches("form[data-workwear-selection] textarea[name=paste]")) {
      event.target.form.elements.resolved_ids.value = "";
      schedulePreview(event.target.form);
    }
  });
  function mount(root) {
    if (window.htmx) root.querySelector("[data-preview-retry]")?.classList.add("d-none");
    for (const select of root.querySelectorAll("select[data-employee-search]")) {
      if (select.dataset.employeeSync) continue;
      select.dataset.employeeSync = "1";
      const hidden = select.form.elements.employee_ids;
      const sync = () => { hidden.value = [...select.selectedOptions].map(option => option.value).join(","); };
      select.addEventListener("change", () => { sync(); schedulePreview(select.form); });
      sync();
    }
  }
  mount(document);
  document.querySelectorAll("#workwear-card").forEach(syncRows);
  const focusedCardRequests = new WeakSet();
  document.addEventListener("htmx:before:request", event => {
    const ctx = event.detail.ctx;
    if (ctx?.target?.id === "workwear-card" && ctx.target.contains(document.activeElement)) {
      focusedCardRequests.add(ctx);
    }
  });
  document.addEventListener("htmx:after:swap", event => {
    mount(document);
    const ctx = event.detail.ctx;
    if (ctx?.target?.id === "workwear-card") {
      const card = document.getElementById("workwear-card");
      if (card) {
        syncRows(card);
        if (focusedCardRequests.has(ctx) && document.activeElement === document.body) {
          (card.querySelector("[data-composition-error]") || card.querySelector("[data-composition-heading]"))?.focus();
        }
      }
    }
    if (ctx?.target?.id !== "workwear-preview" || !current(ctx)) return;
    const target = preview();
    for (const section of target.querySelectorAll("details[data-preview-section]")) {
      if (details.has(section.dataset.previewSection)) section.open = details.get(section.dataset.previewSection);
    }
    pending(target, false);
    const selected = target.querySelector("[data-preview-selected]");
    const count = document.querySelector("[data-preview-people]");
    if (count && selected) count.textContent = selected.dataset.previewSelected;
  });
  function syncRows(card) {
    const boxes = [...card.querySelectorAll("[data-member]")];
    const checked = boxes.filter(box => box.checked);
    const count = checked.length;
    const all = card.querySelector("[data-select-page]");
    const summary = card.querySelector("[data-selected-count]");
    if (summary) summary.textContent = "Выбрано: " + count;
    const add = card.querySelector("[data-add-checked]");
    if (add) add.disabled = count === 0;
    if (all) {
      all.checked = boxes.length > 0 && count === boxes.length;
      all.indeterminate = count > 0 && count < boxes.length;
    }
  }
  document.addEventListener("change", event => {
    const card = event.target.closest("#workwear-card");
    if (card && event.target.matches("[data-select-page]")) {
      card.querySelectorAll("[data-member]").forEach(input => { input.checked = event.target.checked; });
    }
    if (card && event.target.matches("[data-select-page],[data-member]")) syncRows(card);
    if (event.target.matches("[data-exception-filter]")) {
      const mode = event.target.value;
      const result = event.target.closest(".workwear-preview-result");
      for (const row of result.querySelectorAll("[data-exception]")) {
        row.classList.toggle("d-none", mode !== "all" && !row.hasAttribute("data-" + mode));
      }
      result.querySelectorAll("[data-duplicate-column]").forEach(cell => cell.classList.toggle("d-none", mode === "repeated"));
      result.querySelectorAll("[data-repeated-column]").forEach(cell => cell.classList.toggle("d-none", mode === "duplicate"));
    }
    if (event.target.matches("[data-resolved]") && event.target.value) {
      const form = document.querySelector("form[data-workwear-selection]");
      if (!form) return;
      const field = form.elements.resolved_ids;
      const ids = new Set(field.value.split(",").filter(Boolean));
      ids.add(event.target.value);
      field.value = [...ids].join(",");
      schedulePreview(form);
    }
  });
  // Исключения изменяют только исходные значения формы. Итоги заново считает сервер.
  document.addEventListener("click", event => {
    const form = document.querySelector("form[data-workwear-selection]");
    if (form && event.target.closest("[data-clear-people]")) {
      form.querySelector("#workwear-employees").tomselect?.clear(true);
      for (const name of ["employee_ids", "excluded_ids", "resolved_ids", "paste"]) form.elements[name].value = "";
      form.elements.group.checked = false;
      for (const name of ["position", "department"]) {
        const select = form.elements[name];
        if (select.tomselect) select.tomselect.clear(true);
        else select.value = "";
      }
      schedulePreview(form);
      return;
    }
    const button = event.target.closest("[data-exclude-person], [data-restore-person]");
    if (!button || !form) return;
    const field = form.elements.excluded_ids;
    const ids = new Set(field.value.split(",").filter(Boolean));
    if (button.dataset.excludePerson) ids.add(button.dataset.excludePerson);
    else ids.delete(button.dataset.restorePerson);
    field.value = [...ids].join(",");
    schedulePreview(form);
  });
})();
