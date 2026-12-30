/* Только интерфейс: Django проверяет и сохраняет, HTMX передаёт запросы;
   Bootstrap управляет панелями, Tom Select — выбором справочников. */
(() => {
  if (!window.bootstrap) return;

  const elements = (root, selector) => [
    ...(root.matches?.(selector) ? [root] : []),
    ...root.querySelectorAll(selector),
  ];
  const sections = (root, selector) => new Set([
    ...elements(root, selector),
    ...(root.closest?.(selector) ? [root.closest(selector)] : []),
  ]);

  function updateArchive(section) {
    const counter = section.parentElement.querySelector("[data-picker-count]");
    if (!counter) return;
    const count = section.querySelectorAll(".picker-options input[type=checkbox]:checked, .picker-options select option:checked:not([value=''])").length;
    counter.textContent = count ? "Выбрано: " + count : "";
  }
  // Скрытие блока не сбрасывает выбранный файл. Сброс — отдельное действие пользователя.
  function updateUpload(section) {
    const summary = section.closest(".form-field").querySelector("[data-upload-summary]");
    const file = section.querySelector("input[type=file]").files[0];
    const draft = [...section.querySelectorAll("input[name],select[name],textarea[name]")].some(input => input.value);
    const clear = section.querySelector("[data-upload-clear]");
    summary.textContent = file ? "К сохранению: " + file.name : draft ? "Реквизиты документа заполнены" : "";
    clear.hidden = !draft && !section.querySelector("[data-upload-error]");
  }
  // Буквальный поиск по словам: ё/е равнозначны, но й/и и латиница/кириллица различны.
  const normalizeLabel = text => text.toLocaleLowerCase("ru").replaceAll("ё", "е");
  function catalogScore(query) {
    const tokens = normalizeLabel(query).trim().split(/\s+/).filter(Boolean);
    return option => {
      const label = normalizeLabel(option.text);
      if (!tokens.every(token => label.includes(token))) return 0;
      const term = tokens.join(" ");
      return label === term ? 3 : label.startsWith(term) ? 2 : 1;
    };
  }
  // Только справочники; архив использует действующий серверный поиск.
  function enhanceSelect(select) {
    if (!window.TomSelect || select.tomselect || select.disabled ||
        (select.dataset.searchableSelect !== "always" && !select.multiple && select.options.length < 9)) return;
    const collection = select.dataset.remoteCatalog;
    const endpoint = select.dataset.employeeSearch ||
      (collection ? "/catalogs/card-options/" + collection + "/" : null);
    const error = select.parentElement.querySelector("[data-search-error]");
    let lookupError = false;
    let activeQuery = null;
    let ranks = new Map();
    const remote = endpoint ? {
      maxOptions: 40,
      shouldLoad: query => query.trim().length >= 2,
      score: query => option => activeQuery === query ? (ranks.get(String(option.value)) || 0) : 0,
      sortField: [{field: "$score", direction: "desc"}],
      onType: function(query) {
        if (query.trim().length < 2) {
          activeQuery = null;
          ranks = new Map();
          this.clearOptions((option, key) => this.items.includes(key) || key === "");
          this.refreshOptions(false);
        }
      },
      onDropdownClose: function() {
        activeQuery = null;
        ranks = new Map();
        this.clearOptions((option, key) => this.items.includes(key) || key === "");
      },
      load: async function(query, callback) {
        lookupError = false;
        if (error) error.textContent = "";
        try {
          const url = new URL(endpoint, window.location.origin);
          url.searchParams.set("q", query);
          if (select.dataset.remoteHistory === "1") url.searchParams.set("history", "1");
          const response = await fetch(url);
          if (!response.ok) throw new Error("Catalog unavailable");
          const result = await response.json();
          if (select.tomselect !== this || !select.isConnected) return;
          if (this.inputValue() !== query) {
            delete this.loadedSearches[query];
            callback();
            return;
          }
          // The current response defines both membership and ordering; retain selected IDs only.
          this.clearOptions((option, key) => this.items.includes(key) || key === "");
          this.loadedSearches[query] = true;
          activeQuery = query;
          ranks = new Map();
          const options = result.results.map((item, index) => {
            const value = String(item.id ?? item.value);
            ranks.set(value, 40 - index);
            return {value, text: item.label ?? item.text, detail: item.detail ?? item.department ?? ""};
          });
          callback(options.filter(item => !this.options[item.value]));
        } catch {
          if (select.tomselect !== this || !select.isConnected) return;
          if (this.inputValue() !== query) {
            delete this.loadedSearches[query];
            callback();
            return;
          }
          lookupError = true;
          activeQuery = null;
          ranks = new Map();
          if (error) error.textContent = "Поиск недоступен. Повторите запрос.";
          delete this.loadedSearches[query];
          callback();
        }
      },
    } : {};
    const label = select.labels?.[0] ||
      (select.id && select.ownerDocument.querySelector(
        'label[for="' + CSS.escape(select.id) + '"]'
      ));
    if (label && !label.id) label.id = select.id + "_label";
    const labelId = label?.id || null;
    const labelText = select.getAttribute("aria-label") ||
      (label && Array.from(label.childNodes)
        .filter(node => node.nodeType === Node.TEXT_NODE)
        .map(node => node.textContent)
        .join("")
        .trim());
    // Real buttons remain operable by Enter/Space in both selection modes.
    const clearButton = {
      html: () => '<button type="button" class="clear-button btn btn-sm p-0 border-0 lh-1" aria-label="Очистить выбор" title="Очистить выбор">×</button>',
    };
    new TomSelect(select, {
      create: false,
      maxOptions: null,
      diacritics: false,
      score: catalogScore,
      allowEmptyOption: true,
      hideSelected: Boolean(select.dataset.employeeSearch) || !select.multiple,
      closeAfterSelect: !select.multiple,
      placeholder: endpoint ? (collection === "equipment" ? "Госномер, инвентарный номер или название" : "Фамилия или табельный номер") : select.multiple ? "Выберите значения" : undefined,
      ...remote,
      plugins: select.multiple ? {
        dropdown_input: {},
        ...(select.dataset.employeeSearch ? {} : {checkbox_options: {}}),
        remove_button: {title: "Убрать значение"},
        clear_button: clearButton,
      } : endpoint ? {dropdown_input: {}, clear_button: clearButton} : ["dropdown_input"],
      render: {
        ...(endpoint ? {
          option: (item, escape) => '<div>' + escape(item.text) +
            (item.detail ? '<div class="small text-body-secondary">' + escape(item.detail) + '</div>' : "") + '</div>',
        } : {}),
        no_results: () => lookupError ? '<div class="no-results">Поиск недоступен</div>' : '<div class="no-results">Ничего не найдено</div>',
        not_loading: () => '<div class="no-results">Введите не менее двух символов</div>',
      },
    });
    const widget = select.tomselect;
    // Keep Tom Select's internal active option (needed on reopening), but expose
    // aria-activedescendant only while its controlled listbox is open.
    const syncActiveDescendant = () => {
      const active = widget.activeOption;
      if (widget.isOpen && active?.id && widget.dropdown_content.contains(active)) {
        widget.focus_node.setAttribute("aria-activedescendant", active.id);
      } else {
        widget.focus_node.removeAttribute("aria-activedescendant");
      }
    };
    widget.hook("after", "setActiveOption", syncActiveDescendant);
    widget.hook("after", "close", syncActiveDescendant);
    widget.on("dropdown_open", syncActiveDescendant);
    syncActiveDescendant();
    // Remote lists start without options. Tom Select's default ArrowDown
    // handler only opens a closed list when it already has selectable options.
    // Open the existing dropdown/search via its public API instead; do not
    // intercept navigation or selection once the list is open.
    if (endpoint) widget.focus_node.addEventListener("keydown", event => {
      if (event.key !== "ArrowDown" || event.target !== widget.focus_node ||
          widget.focus_node.getAttribute("aria-expanded") !== "false" ||
          select.disabled || event.altKey || event.ctrlKey || event.metaKey) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      widget.refreshOptions(false);
      widget.open();
    }, {capture:true});
    if (labelId) {
      // The hidden native select submits the value; the visible Tom Select control
      // is the keyboard and assistive-technology interaction point.
      select.setAttribute("aria-labelledby", labelId);
      widget.focus_node.setAttribute("aria-labelledby", labelId);
      widget.dropdown_content.setAttribute("aria-labelledby", labelId);
      widget.control.setAttribute("aria-labelledby", labelId);
    }
    for (const attr of ["aria-invalid", "aria-describedby", "aria-required"]) {
      if (select.hasAttribute(attr)) widget.focus_node.setAttribute(attr, select.getAttribute(attr));
    }
    if (select.required) widget.focus_node.setAttribute("aria-required", "true");
    widget.control_input.setAttribute(
      "aria-label",
      labelText ? "Поиск: " + labelText : "Поиск по списку"
    );
    // Tom Select replaces the native select with an accessible combobox.
    // Keep the native form control out of the accessibility tree to avoid
    // exposing a second, visually hidden and non-operable select.
    if (!select.hasAttribute("aria-hidden")) {
      select.dataset.veqtaA11yHidden = "1";
      select.setAttribute("aria-hidden", "true");
    }
    if (select.hasAttribute("aria-label")) select.tomselect.dropdown_content.setAttribute("aria-label", select.getAttribute("aria-label"));
    select.tomselect.control.querySelector("button.clear-button")?.addEventListener("keydown", event => {
      // The widget must not consume the native button's activation keys.
      if (event.key === " " || event.key === "Enter") event.stopPropagation();
    });
  }
  document.addEventListener("veqta:enhance-select", event => enhanceSelect(event.detail));
  function destroySelects(root) {
    if (!root) return;
    // Освобождаем все экземпляры Tom Select, включая удалённый подбор.
    const destroy = select => {
      if (!select.tomselect) return;
      select.tomselect.destroy();
      if (select.dataset.veqtaA11yHidden === "1") {
        select.removeAttribute("aria-hidden");
        delete select.dataset.veqtaA11yHidden;
      }
    };
    if (root.matches?.("select")) destroy(root);
    root.querySelectorAll("select").forEach(destroy);
  }
  const registryStates = new WeakMap();
  const registry = target => target?.matches("#work-results,#document-results");
  function rememberRegistry(ctx, target) {
    if (!registry(target)) return;
    const active = document.activeElement;
    const form = ctx.sourceElement?.closest("form.filter-panel");
    if (!form || !target.contains(form)) {
      const link = ctx.sourceElement?.closest("[data-registry-nav]");
      if (link && target.contains(link) && link.contains(active)) {
        registryStates.set(ctx, {id: target.id, navigation: link.dataset.registryNav});
      }
      return;
    }
    const toggle = form.querySelector("[data-registry-filter-toggle]");
    const enhanced = elements(form, "select").find(select => select.tomselect?.wrapper.contains(active));
    const focus = enhanced || (form.contains(active) && active.id ? active : null);
    registryStates.set(ctx, {
      id: target.id,
      expanded: toggle?.getAttribute("aria-expanded") === "true",
      focusId: focus?.id,
      dropdownOpen: Boolean(enhanced?.tomselect.isOpen),
    });
  }
  function restoreRegistry(ctx) {
    const state = registryStates.get(ctx);
    if (!state) return;
    registryStates.delete(ctx);
    const target = document.getElementById(state.id);
    if (state.navigation) {
      const link = state.navigation === "page" || !target ? null : elements(target, "[data-registry-nav]").find(node => node.dataset.registryNav === state.navigation);
      (link || target?.querySelector(".registry-table"))?.focus({preventScroll:true});
      return;
    }
    const toggle = target?.querySelector("[data-registry-filter-toggle]");
    const panel = target?.querySelector("[data-registry-filters]");
    if (toggle && panel) {
      panel.classList.toggle("show", state.expanded);
      toggle.classList.toggle("collapsed", !state.expanded);
      toggle.setAttribute("aria-expanded", String(state.expanded));
    }
    const field = state.focusId && document.getElementById(state.focusId);
    if (!field || !target?.contains(field)) return;
    if (field.tomselect) {
      field.tomselect.focus_node.focus({preventScroll:true});
      if (state.dropdownOpen) field.tomselect.open();
      else field.tomselect.close();
    } else if (document.activeElement !== field) {
      field.focus({preventScroll:true});
    }
  }
  document.addEventListener("htmx:before:swap", event => {
    for (const task of event.detail.tasks) {
      if (task.swapSpec.style === "outerHTML") rememberRegistry(event.detail.ctx, task.target);
      if (["innerHTML", "outerHTML", "delete"].includes(task.swapSpec.style))
        destroySelects(task.target);
    }
  });
  // Название рассчитывает Django; браузер передаёт только текущие реквизиты.
  function preview(form) {
    if (!form) return;
    const target = form.querySelector("#name-preview");
    if (!target) return;
    const original = form.querySelector("[name=preview_original]");
    if (original) original.value = form.querySelector("input[type=file]")?.files[0]?.name || "";
    target.dispatchEvent(new CustomEvent("veqta-name"));
  }
  // Фрагменты HTMX заменяют DOM; новые поля получают ту же настройку, без повторного оборачивания.
  function filterDepartments(form) {
    const departments = form?.querySelector("select[data-context-organizations]");
    const organizations = form?.querySelector("select[name=organizations]");
    if (!departments || !organizations) return;
    const selected = new Set(Array.from(organizations.selectedOptions, option => option.value));
    const current = new Set(Array.from(departments.selectedOptions, option => option.value));
    const retained = new Set(JSON.parse(departments.dataset.contextRetained).map(String));
    const pairs = JSON.parse(departments.dataset.contextOrganizations);
    const disabled = key => selected.size > 0 && !current.has(key) && !retained.has(key) &&
      !(pairs[key] || []).some(org => selected.has(String(org)));
    for (const option of departments.options) option.disabled = disabled(option.value);
    const control = departments.tomselect;
    if (control) {
      for (const [key, option] of Object.entries(control.options)) {
        const next = disabled(key);
        if (!!option.disabled !== next) control.updateOption(key, {...option, disabled: next});
      }
      control.refreshOptions(false);
    }
  }
  function filterClassification(form, changed = false) {
    const operation = form?.querySelector("select[data-classification-parents]");
    const direction = form?.querySelector("select[data-direct-directions]");
    if (!operation || !direction) return;
    const parents = JSON.parse(operation.dataset.classificationParents);
    const direct = JSON.parse(direction.dataset.directDirections).map(String).includes(direction.value);
    const disabled = key => key !== "" && (direct || (direction.value !== "" && String(parents[key]) !== direction.value));
    const control = operation.tomselect;
    if (changed && disabled(operation.value)) {
      if (control) control.clear(true);
      else operation.value = "";
    }
    for (const option of operation.options) option.disabled = disabled(option.value);
    if (control) {
      for (const [key, option] of Object.entries(control.options)) {
        const next = disabled(key);
        if (!!option.disabled !== next) control.updateOption(key, {...option, disabled: next});
      }
      control.refreshOptions(false);
    }
    const field = operation.closest(".form-field");
    if (field) field.hidden = direct && (changed || !operation.hasAttribute("aria-invalid"));
  }
  function initialize(root) {
    elements(root, "[data-js-only].d-none").forEach(element => {
      element.classList.remove("d-none");
      element.removeAttribute("data-js-only");
    });
    elements(root, "[data-dropdown-fallback]").forEach(menu => {
      menu.classList.remove("show", "position-static");
      menu.removeAttribute("data-dropdown-fallback");
    });
    elements(root, "[data-collapse-fallback]").forEach(panel => {
      panel.classList.add("collapse");
      panel.removeAttribute("data-collapse-fallback");
    });
    elements(root, "[data-modal-fallback]").forEach(dialog => {
      dialog.classList.remove("d-block", "position-static");
      dialog.classList.add("fade");
      dialog.removeAttribute("data-modal-fallback");
    });
    elements(root, "select[data-searchable-select]").forEach(enhanceSelect);
    elements(root, "select[data-classification-parents]").forEach(select => filterClassification(select.form));
    elements(root, "select[data-context-organizations]").forEach(select => filterDepartments(select.form));
    sections(root, ".optional-archive").forEach(updateArchive);
    sections(root, ".context-original").forEach(updateUpload);
  }
  initialize(document);
  // HTMX 4 exposes the actual inserted nodes, including outerHTML replacements.
  document.addEventListener("htmx:after:settle", event => {
    for (const root of event.detail.newContent || []) {
      if (root instanceof Element && root.isConnected) initialize(root);
    }
  });
  document.addEventListener("change", event => {
    const archive = event.target.closest(".optional-archive");
    if (archive) updateArchive(archive);
    const upload = event.target.closest(".context-original");
    if (upload) updateUpload(upload);
    if (event.target.name === "direction") filterClassification(event.target.form, true);
    if (["organizations","departments"].includes(event.target.name)) filterDepartments(event.target.form);
    if (["direction","operation_kind","document_kind","organizations","departments","period_start","period_end","number","document_date","file"].includes(event.target.name)) preview(event.target.form);
  });
  document.addEventListener("input", event => {
    if (event.target.name === "number") preview(event.target.form);
    const upload = event.target.closest(".context-original");
    if (upload) updateUpload(upload);
  });

  document.addEventListener("click", event => {
    const clear = event.target.closest("[data-upload-clear]");
    if (clear) {
      const section = clear.closest(".context-original");
      section.querySelectorAll("input[name],select[name],textarea[name]").forEach(input => {
        if (input.tomselect) input.tomselect.clear();
        else {
          input.value = "";
          input.dispatchEvent(new Event("change", {bubbles:true}));
        }
      });
      section.querySelectorAll("[data-upload-error]").forEach(error => error.remove());
      updateUpload(section);
      const toggle = section.closest(".form-field").querySelector('[aria-controls="' + section.id + '"]');
      bootstrap.Collapse.getOrCreateInstance(section, {toggle:false}).hide();
      toggle?.focus();
      return;
    }
    // Календарная дата берётся с сервера; UTC используется только для вычисления границ месяца.
    const preset = event.target.closest("[data-period]");
    if (preset) {
      const form = preset.closest("form");
      const start = form.querySelector("[name=period_start]");
      const end = form.querySelector("[name=period_end]");
      const [year, month] = preset.closest("[data-today]").dataset.today.split("-").map(Number);
      const offset = preset.dataset.period === "previous" ? -1 : 0;
      const iso = date => date.toISOString().slice(0,10);
      start.value = preset.dataset.period === "clear" ? "" : iso(new Date(Date.UTC(year,month-1+offset,1)));
      end.value = preset.dataset.period === "clear" ? "" : iso(new Date(Date.UTC(year,month+offset,0)));
      end.dispatchEvent(new Event("change", {bubbles:true}));
      return;
    }
    // Меняем URL формы на выбранное назначение, не пересоздавая поле выбранного файла.
    const link = event.target.closest("[data-purpose-choice]");
    if (!link || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const form = link.closest("form");
    if (!form) return;
    event.preventDefault();
    form.action = link.href;
    if (form.hasAttribute("hx-post")) {
      form.setAttribute("hx-post", link.getAttribute("href"));
      window.htmx.process(form);
    }
    form.querySelectorAll("[data-purpose-choice]").forEach(choice => {
      choice.classList.toggle("active", choice === link);
      if (choice === link) choice.setAttribute("aria-current", "true");
      else choice.removeAttribute("aria-current");
    });
  });

  const overlay = target => {
    if (target?.id === "action-panel-content") return [target.parentElement, bootstrap.Offcanvas];
    if (target?.id === "action-modal-content") return [target.closest(".modal"), bootstrap.Modal];
    return null;
  };
  // Bootstrap's focusin trap handles moves to other document elements, but
  // Chromium can move focus to browser chrome after the last tab stop
  // (document.activeElement becomes BODY). Wrap only the two overlay edges;
  // Bootstrap remains responsible for the dialog lifecycle and focus trap.
  document.addEventListener("keydown", event => {
    if (event.key !== "Tab" || event.defaultPrevented || event.altKey || event.ctrlKey || event.metaKey) return;
    const dialog = event.target.closest?.("#action-panel.show,#action-modal.show");
    if (!dialog) return;
    const candidates = [...dialog.querySelectorAll(
      'a[href],button,input,select,textarea,summary,[tabindex],[contenteditable="true"]'
    )].filter(element =>
      element.tabIndex >= 0 && !element.matches(":disabled") &&
      !element.closest('[hidden],[inert],[aria-hidden="true"]') &&
      element.getClientRects().length && getComputedStyle(element).visibility === "visible" &&
      (typeof element.checkVisibility !== "function" || element.checkVisibility())
    );
    // Positive tabindex (if present) precedes natural DOM-order tab stops.
    candidates.sort((a,b) => (a.tabIndex || Infinity) - (b.tabIndex || Infinity));
    const first = candidates[0];
    const last = candidates.at(-1);
    const active = document.activeElement;
    if (!first) return;
    const edge = event.shiftKey ? active === first || active === dialog : active === last;
    if (!edge) return;
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
  });
  let opener = null;
  // Маркер подтверждённого POST отличаем от результата последующего GET карточки.
  let refreshing = null;
  document.addEventListener("htmx:before:request", event => {
    const ctx = event.detail.ctx;
    if (overlay(ctx?.target) && ctx.request.method === "GET" && !ctx.target.closest(".show")) {
      opener = ctx.sourceElement;
    }
  });
  document.addEventListener("htmx:after:swap", event => {
    const ctx = event.detail.ctx;
    restoreRegistry(ctx);
    const target = ctx?.target;
    if (registry(target) && ctx.response?.status < 400) document.querySelector("[data-registry-error]")?.remove();
    const current = overlay(target);
    if (!current) {
      if (refreshing && target?.id === refreshing) {
        const heading = document.getElementById(refreshing)?.querySelector("h1");
        refreshing = null;
        document.querySelector("[data-refresh-error]")?.remove();
        heading?.setAttribute("tabindex", "-1");
        heading?.focus({preventScroll:true});
      }
      return;
    }
    const [element, Component] = current;
    const instance = Component.getOrCreateInstance(element);
    const saved = target.querySelector("[data-action-saved]");
    if (saved) {
      refreshing = document.querySelector("[data-action-refresh]")?.id || null;
      instance.hide();
      const toast = document.querySelector("#action-toast");
      if (toast) {
        toast.querySelector(".toast-body").textContent = saved.textContent.trim();
        bootstrap.Toast.getOrCreateInstance(toast).show();
      }
      document.body.dispatchEvent(new CustomEvent("veqta-card-saved", {bubbles:true}));
    } else {
      const wasOpen = element.classList.contains("show");
      instance.show();
      if (wasOpen && ctx.request?.method === "POST") {
        const invalid = elements(target, '[aria-invalid="true"]')
          .map(field => field.tomselect?.focus_node || field)
          .find(field => field.getClientRects().length);
        const heading = target.querySelector("h2");
        if (!invalid) heading?.setAttribute("tabindex", "-1");
        (invalid || heading)?.focus({preventScroll:true});
      }
    }
  });
  for (const eventName of ["hidden.bs.modal", "hidden.bs.offcanvas"]) {
    document.addEventListener(eventName, event => {
      if (!event.target.matches("#action-panel,#action-modal")) return;
      if (!refreshing && opener?.isConnected) {
        // Dropdown items are hidden after activation; return to the visible trigger.
        const target = opener.getClientRects().length ? opener : opener.closest(".dropdown")?.querySelector('[data-bs-toggle="dropdown"]');
        target?.focus({preventScroll:true});
      }
      opener = null;
      const content = event.target.querySelector("#action-panel-content,#action-modal-content");
      destroySelects(content);
      content.replaceChildren();
    });
  }
  function showActionError(ctx, message) {
    const location = ctx.target.closest(".show") ? ctx.target : document.querySelector("#messages");
    if (!location) return;
    location.querySelector("[data-transport-error]")?.remove();
    const alert = document.createElement("div");
    alert.className = "alert alert-danger m-2";
    alert.role = "alert";
    alert.dataset.transportError = "";
    alert.textContent = message;
    location.prepend(alert);
  }
  // Если POST уже подтверждён, повторять можно только GET карточки.
  function refreshFailed(ctx) {
    if (!refreshing || ctx?.target?.id !== refreshing) return false;
    refreshing = null;
    const location = document.querySelector("#messages");
    location.querySelector("[data-refresh-error]")?.remove();
    const alert = document.createElement("div");
    alert.className = "alert alert-warning";
    alert.role = "alert";
    alert.dataset.refreshError = "";
    alert.textContent = "Действие сохранено, но карточка не обновилась. Не отправляйте его повторно. ";
    const reload = document.createElement("a");
    reload.href = window.location.href;
    reload.className = "alert-link";
    reload.textContent = "Обновить карточку";
    alert.append(reload);
    location.prepend(alert);
    reload.focus({preventScroll:true});
    return true;
  }
  function registryFailed(ctx) {
    if (!registry(ctx?.target)) return false;
    // HTMX 4 can update history even when the response has swap:none.
    ctx.swap = "none";
    ctx.push = "false";
    ctx.replace = "false";
    // Response history headers take precedence over request attributes in HTMX 4.
    if (ctx.hx) {
      ctx.hx.pushurl = "false";
      ctx.hx.replaceurl = "false";
    }
    const location = document.querySelector("#messages");
    if (!location) return false;
    location.querySelector("[data-registry-error]")?.remove();
    const alert = document.createElement("div");
    alert.className = "alert alert-warning py-2";
    alert.role = "alert";
    alert.dataset.registryError = "";
    alert.textContent = "Не удалось обновить результаты. Текущий список сохранён. Повторите поиск.";
    location.prepend(alert);
    return true;
  }
  document.addEventListener("htmx:error", event => {
    const ctx = event.detail.ctx;
    if (registryFailed(ctx) || refreshFailed(ctx) || !overlay(ctx?.target)) return;
    showActionError(ctx, "Соединение прервано. Проверьте карточку перед повтором; действие могло быть сохранено.");
  });
  document.addEventListener("htmx:response:error", event => {
    const ctx = event.detail.ctx;
    if (registryFailed(ctx) || refreshFailed(ctx) || !overlay(ctx?.target) || ctx.response.status === 409) return;
    showActionError(ctx, "Действие не подтверждено. Код " + ctx.response.status + ". Проверьте актуальную карточку перед повтором.");
  });
})();
