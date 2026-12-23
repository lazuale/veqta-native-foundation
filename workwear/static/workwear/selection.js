/* Работа с выбором, без клиентской модели заявки и без синхронизации её состава. */
(() => {
  // Предпросмотр — только чтение на сервере. Итог устаревает при изменении выбора.
  function schedulePreview(form) {
    if (!form) return;
    const target = document.querySelector("#workwear-preview");
    if (!target) return;
    if (window.htmx) form.querySelector("[data-preview-retry]")?.classList.add("d-none");
    target.replaceChildren();
    const count = form.querySelector("[data-preview-people]");
    if (count) count.textContent = "—";
    const hasPeople = form.elements.employee_ids.value || form.elements.paste.value.trim() || form.elements.group.checked;
    if (hasPeople) {
      form.dispatchEvent(new CustomEvent("workwear-preview"));
    } else {
      const empty = document.querySelector("#workwear-empty-preview");
      if (empty) target.append(empty.content.cloneNode(true));
      if (count) count.textContent = "0";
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
            .catch(() => {
              // Ошибочный запрос нельзя считать загруженным: повторный ввод должен обращаться к серверу.
              delete this.loadedSearches[query];
              if (error) error.textContent = "Поиск недоступен. Повторите запрос.";
              callback();
            });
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
  document.addEventListener("htmx:after:swap", () => {
    mount(document);
    const selected = document.querySelector("#workwear-preview [data-preview-selected]");
    const count = document.querySelector("[data-preview-people]");
    if (count && selected) count.textContent = selected.dataset.previewSelected;
  });
  function syncRows(card) {
    const boxes = [...card.querySelectorAll("[data-member]")];
    const checked = boxes.filter(box => box.checked);
    const ids = checked.map(input => input.value).join(",");
    const count = checked.length;
    for (const selector of ["form[data-workwear-remove]", "form[data-selected-people]"]) {
      const field = card.querySelector(selector + " input[name=employee_ids]");
      if (field) field.value = ids;
    }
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
