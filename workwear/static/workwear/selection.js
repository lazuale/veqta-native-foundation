/* Работа с выбором, без клиентской модели заявки и без синхронизации её состава. */
(() => {
  // Предпросмотр — только чтение на сервере. Итог устаревает при изменении выбора.
  function schedulePreview(form) {
    if (!form) return;
    const target = document.querySelector("#workwear-preview");
    if (!target) return;
    target.replaceChildren();
    const hasPeople = form.elements.employee_ids.value || form.elements.paste.value.trim() || form.elements.group.checked;
    if (hasPeople && form.elements.items.selectedOptions.length) {
      form.dispatchEvent(new CustomEvent("workwear-preview"));
    } else {
      const hint = document.createElement("p");
      hint.className = "text-body-secondary mb-0";
      hint.textContent = "Выберите сотрудников и позиции СИЗ.";
      target.append(hint);
    }
  }
  document.addEventListener("htmx:before:request", event => {
    const form = event.detail.ctx?.sourceElement?.closest("form[data-workwear-selection]");
    if (form) {
      form.inert = true;
      document.querySelector("#workwear-preview")?.replaceChildren();
    }
  });
  document.addEventListener("htmx:finally:request", event => {
    const form = event.detail.ctx?.sourceElement?.closest("form[data-workwear-selection]");
    if (form) form.inert = false;
  });
  for (const name of ["htmx:error", "htmx:response:error"]) {
    document.addEventListener(name, event => {
      if (event.detail.ctx?.target?.id !== "workwear-preview") return;
      const target = document.querySelector("#workwear-preview");
      if (!target) return;
      const alert = document.createElement("div");
      alert.className = "alert alert-danger mt-2 mb-0";
      alert.setAttribute("role", "alert");
      alert.textContent = "Проверка не выполнена. Повторите подбор.";
      target.replaceChildren(alert);
    });
  }
  document.addEventListener("change", event => {
    const form = event.target.closest("form[data-workwear-selection]");
    if (form && ["items", "group", "position", "department"].includes(event.target.name)) schedulePreview(form);
  });
  // При редактировании вставленного списка нельзя подтвердить старый результат.
  document.addEventListener("input", event => {
    if (event.target.matches("form[data-workwear-selection] textarea[name=paste]")) schedulePreview(event.target.form);
  });
  function mount(root) {
    for (const select of root.querySelectorAll("select[data-employee-search]")) {
      if (!window.TomSelect || select.tomselect) continue;
      const hidden = select.form.elements.employee_ids;
      const error = select.parentElement.querySelector("[data-search-error]");
      const sync = () => { hidden.value = [...select.selectedOptions].map(option => option.value).join(","); };
      new TomSelect(select, {
        create: false,
        valueField: "value",
        labelField: "text",
        searchField: ["text"],
        hideSelected: true,
        closeAfterSelect: false,
        maxOptions: 40,
        placeholder: "ФИО или табельный номер",
        plugins: ["remove_button", "dropdown_input"],
        shouldLoad: query => query.trim().length >= 2,
        load: function(query, callback) {
          const url = new URL(select.dataset.employeeSearch, window.location.origin);
          url.searchParams.set("q", query);
          fetch(url, {credentials: "same-origin"})
            .then(response => { if (!response.ok) throw new Error("Поиск недоступен"); return response.json(); })
            .then(data => { if (error) error.textContent = ""; callback(data.results); })
            .catch(() => { if (error) error.textContent = "Поиск недоступен. Повторите запрос."; callback(); });
        },
        onChange: () => { sync(); schedulePreview(select.form); },
        render: {
          option: (item, escape) => '<div>' + escape(item.text) + '<div class="small text-body-secondary">' + escape(item.department || "") + '</div></div>',
          no_results: () => '<div class="no-results">Ничего не найдено</div>',
        },
      });
      sync();
    }
  }
  mount(document);
  document.addEventListener("htmx:after:swap", () => mount(document));
  function syncRows(card) {
    const hidden = card.querySelector("form[data-workwear-remove] input[name=employee_ids]");
    const ids = [...card.querySelectorAll("[data-member]:checked")].map(input => input.value).join(",");
    if (hidden) hidden.value = ids;
    const selected = card.querySelector("form[data-selected-people] input[name=employee_ids]");
    if (selected) selected.value = ids;
    const all = card.querySelector("[data-select-page]");
    const boxes = [...card.querySelectorAll("[data-member]")];
    const count = boxes.filter(box => box.checked).length;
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
    const preview = event.target.closest("form[data-workwear-preview]");
    if (preview && event.target.matches("[data-resolved]")) {
      preview.elements.resolved_ids.value = [...preview.querySelectorAll("[data-resolved]")]
        .map(select => select.value).filter(Boolean).join(",");
    }
  });
  // Исключения изменяют только исходные значения формы. Итоги заново считает сервер.
  document.addEventListener("click", event => {
    const button = event.target.closest("[data-exclude-person], [data-restore-person]");
    const form = document.querySelector("form[data-workwear-selection]");
    if (!button || !form) return;
    const field = form.elements.excluded_ids;
    const ids = new Set(field.value.split(",").filter(Boolean));
    if (button.dataset.excludePerson) ids.add(button.dataset.excludePerson);
    else ids.delete(button.dataset.restorePerson);
    field.value = [...ids].join(",");
    schedulePreview(form);
  });
  document.addEventListener("submit", event => {
    if (event.target.matches("form[data-confirm]") && !window.confirm(event.target.dataset.confirm)) event.preventDefault();
  });
})();
