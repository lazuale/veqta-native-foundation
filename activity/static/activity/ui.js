/* Только интерфейс: Django проверяет и сохраняет, HTMX передаёт запросы;
   Bootstrap управляет списками, панелями, фокусом и закрытием. */
(() => {
  if (!window.bootstrap) return;
  document.documentElement.classList.remove("no-js");

  function updateChoices(picker) {
    const labels = [...picker.querySelectorAll("input[type=checkbox]:checked")]
      .map(input => input.labels[0]?.textContent.trim()).filter(Boolean);
    picker.querySelector("[data-choice-summary]").textContent =
      labels.length ? labels.slice(0, 2).join(", ") + (labels.length > 2 ? " +" + (labels.length - 2) : "") : "Выберите значения";
  }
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
    const draft = [...section.querySelectorAll("input,select,textarea")].some(input => input.value);
    const clear = section.querySelector("[data-upload-clear]");
    summary.textContent = file ? "К сохранению: " + file.name : draft ? "Оригинал: заполнены реквизиты" : "";
    clear.hidden = !draft && !section.querySelector("[data-upload-error]");
  }
  // Длинный справочник остаётся обычным select; Bootstrap добавляет поиск и меню.
  const enhanced = new WeakSet();
  function enhanceSelect(select) {
    if (select.options.length < 9 || enhanced.has(select) || select.disabled) return;
    const stale = select.closest(".single-picker");
    if (stale) stale.replaceWith(select);
    enhanced.add(select);
    const picker = document.createElement("div");
    picker.className = "dropdown single-picker";
    picker.innerHTML = '<button type="button" class="btn form-select text-start" data-bs-toggle="dropdown" data-bs-auto-close="outside" aria-expanded="false"></button><div class="dropdown-menu w-100 p-2"><input type="search" class="form-control form-control-sm mb-2" placeholder="Поиск…" aria-label="Поиск в списке"><div class="catalog-options"></div></div>';
    const button = picker.querySelector("button");
    const search = picker.querySelector("input");
    const list = picker.querySelector(".catalog-options");
    const label = select.labels[0];
    button.setAttribute("aria-label", label?.textContent.trim() || select.name);
    select.before(picker);
    picker.prepend(select);
    select.classList.add("visually-hidden");
    select.tabIndex = -1;
    select.setAttribute("aria-hidden", "true");
    for (const option of select.options) {
      const row = document.createElement("button");
      row.type = "button";
      row.className = "dropdown-item rounded-1";
      row.textContent = option.text;
      row.disabled = option.disabled;
      row.dataset.value = option.value;
      row.addEventListener("click", () => {
        select.value = option.value;
        select.dispatchEvent(new Event("change", {bubbles:true}));
        bootstrap.Dropdown.getOrCreateInstance(button).hide();
        button.focus();
      });
      list.append(row);
    }
    const update = () => {
      button.textContent = select.selectedOptions[0]?.text || "Выберите вариант";
      button.classList.remove("is-invalid");
      list.querySelectorAll("button").forEach(row => row.classList.toggle("active", row.dataset.value === select.value));
    };
    select.addEventListener("change", update);
    select.addEventListener("invalid", event => {
      event.preventDefault();
      button.classList.add("is-invalid");
      bootstrap.Dropdown.getOrCreateInstance(button).show();
      search.focus();
    });
    label?.addEventListener("click", event => {event.preventDefault(); button.focus();});
    search.addEventListener("input", () => {
      const q = search.value.trim().toLocaleLowerCase("ru");
      list.querySelectorAll("button").forEach(row => row.hidden = !row.textContent.toLocaleLowerCase("ru").includes(q));
    });
    button.addEventListener("shown.bs.dropdown", () => {
      search.value = "";
      search.dispatchEvent(new Event("input"));
      search.focus();
    });
    search.addEventListener("keydown", event => {
      if (event.key === "ArrowDown" || event.key === "Enter") {
        event.preventDefault();
        list.querySelector("button:not([hidden]):not([disabled])")?.focus();
      }
    });
    update();
  }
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
  function initialize(root) {
    root.querySelectorAll(".catalog-picker").forEach(updateChoices);
    root.querySelectorAll("select[data-searchable-select]").forEach(enhanceSelect);
    root.querySelectorAll(".optional-archive").forEach(updateArchive);
    root.querySelectorAll(".context-original").forEach(updateUpload);
  }
  initialize(document);
  document.addEventListener("change", event => {
    const picker = event.target.closest(".catalog-picker");
    if (picker) updateChoices(picker);
    const archive = event.target.closest(".optional-archive");
    if (archive) updateArchive(archive);
    const upload = event.target.closest(".context-original");
    if (upload) updateUpload(upload);
    if (["direction","operation_kind","document_kind","organizations","sites","period_start","period_end","number","document_date","file"].includes(event.target.name)) preview(event.target.form);
  });
  document.addEventListener("input", event => {
    if (event.target.name === "number") preview(event.target.form);
    const upload = event.target.closest(".context-original");
    if (upload) updateUpload(upload);
    if (!event.target.matches("[data-choice-filter]")) return;
    const value = event.target.value.trim().toLocaleLowerCase("ru");
    event.target.closest(".catalog-picker").querySelectorAll(".form-check").forEach(row => {
      row.hidden = !row.textContent.toLocaleLowerCase("ru").includes(value);
    });
  });
  document.addEventListener("shown.bs.dropdown", event => {
    event.target.closest(".catalog-picker")?.querySelector("[data-choice-filter]")?.focus();
  });

  document.addEventListener("click", event => {
    const clear = event.target.closest("[data-upload-clear]");
    if (clear) {
      const section = clear.closest(".context-original");
      section.querySelectorAll("input,select,textarea").forEach(input => {
        input.value = "";
        input.dispatchEvent(new Event("change", {bubbles:true}));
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
  let opener = null;
  // Маркер подтверждённого POST отличаем от результата последующего GET карточки.
  let refreshing = false;
  document.addEventListener("htmx:before:request", event => {
    const ctx = event.detail.ctx;
    if (overlay(ctx?.target) && ctx.request.method === "GET" && !ctx.target.closest(".show")) {
      opener = ctx.sourceElement;
    }
  });
  document.addEventListener("htmx:after:swap", event => {
    initialize(document);
    const target = event.detail.ctx?.target;
    const current = overlay(target);
    if (!current) {
      if (refreshing && document.querySelector("#work-card") && target?.id === "work-card") {
        refreshing = false;
        document.querySelector("[data-refresh-error]")?.remove();
        document.querySelector("#work-card h1")?.setAttribute("tabindex", "-1");
        document.querySelector("#work-card h1")?.focus({preventScroll:true});
      }
      return;
    }
    const [element, Component] = current;
    const instance = Component.getOrCreateInstance(element);
    if (target.querySelector("[data-action-saved]")) {
      refreshing = true;
      instance.hide();
      document.body.dispatchEvent(new CustomEvent("veqta-work-saved", {bubbles:true}));
    } else {
      instance.show();
    }
  });
  for (const eventName of ["hidden.bs.modal", "hidden.bs.offcanvas"]) {
    document.addEventListener(eventName, event => {
      if (!event.target.matches("#action-panel,#action-modal")) return;
      if (!refreshing && opener?.isConnected) opener.focus();
      opener = null;
      event.target.querySelector("#action-panel-content,#action-modal-content").replaceChildren();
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
    if (!refreshing || ctx?.target?.id !== "work-card") return false;
    refreshing = false;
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
  document.addEventListener("htmx:error", event => {
    const ctx = event.detail.ctx;
    if (refreshFailed(ctx) || !overlay(ctx?.target)) return;
    showActionError(ctx, "Соединение прервано. Проверьте карточку перед повтором; действие могло быть сохранено.");
  });
  document.addEventListener("htmx:response:error", event => {
    const ctx = event.detail.ctx;
    if (refreshFailed(ctx) || !overlay(ctx?.target) || ctx.response.status === 409) return;
    showActionError(ctx, "Действие не подтверждено. Код " + ctx.response.status + ". Проверьте актуальную карточку перед повтором.");
  });
})();
