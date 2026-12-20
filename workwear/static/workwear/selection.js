/* Работа с выбором, без клиентской модели заявки и без синхронизации её состава. */
(() => {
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
        closeAfterSelect: true,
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
        onChange: sync,
        render: {
          option: (item, escape) => '<div>' + escape(item.text) + '<div class="small text-body-secondary">' + escape(item.department || "") + '</div></div>',
          no_results: () => '<div class="no-results">Ничего не найдено</div>',
        },
      });
      sync();
    }
  }
  mount(document);
  function cleanup(root) {
    root?.querySelectorAll("select[data-employee-search]").forEach(select => select.tomselect?.destroy());
  }
  document.addEventListener("htmx:before:swap", event => {
    for (const task of event.detail.tasks || []) {
      if (["innerHTML", "outerHTML", "delete"].includes(task.swapSpec.style)) cleanup(task.target);
    }
  });
  document.addEventListener("htmx:after:swap", () => mount(document));
  function syncRows(card) {
    const hidden = card.querySelector("form[data-workwear-remove] input[name=employee_ids]");
    if (hidden) hidden.value = [...card.querySelectorAll("[data-member]:checked")].map(input => input.value).join(",");
    const all = card.querySelector("[data-select-page]");
    const boxes = [...card.querySelectorAll("[data-member]")];
    const count = boxes.filter(box => box.checked).length;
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
  document.addEventListener("click", event => {
    const button = event.target.closest("[data-add-checked]");
    if (!button) return;
    const card = button.closest("#workwear-card");
    const picker = card.querySelector("select[data-employee-search]")?.tomselect;
    if (!picker) return;
    for (const input of card.querySelectorAll("[data-member]:checked")) {
      picker.addOption({value: input.value, text: input.dataset.label});
      picker.addItem(input.value);
    }
    card.querySelector("form[data-workwear-selection] select[name=items]")?.tomselect?.focus();
  });
  document.addEventListener("submit", event => {
    if (event.target.matches("form[data-confirm]") && !window.confirm(event.target.dataset.confirm)) event.preventDefault();
  });
})();
