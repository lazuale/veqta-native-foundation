/* Presentation only. Django validates and mutates; HTMX transports;
   Bootstrap manages dropdowns, overlays, focus trap and dismissal. */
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
  function initialize(root) {
    root.querySelectorAll(".catalog-picker").forEach(updateChoices);
    root.querySelectorAll(".optional-archive").forEach(updateArchive);
  }
  initialize(document);
  document.addEventListener("change", event => {
    const picker = event.target.closest(".catalog-picker");
    if (picker) updateChoices(picker);
    const archive = event.target.closest(".optional-archive");
    if (archive) updateArchive(archive);
  });
  document.addEventListener("input", event => {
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
  document.addEventListener("htmx:response:error", event => {
    const ctx = event.detail.ctx;
    if (!overlay(ctx?.target) || ctx.response.status === 409) return;
    const location = ctx.target.closest(".show") ? ctx.target : document.querySelector("#messages");
    if (!location) return;
    const alert = document.createElement("div");
    alert.className = "alert alert-danger m-2";
    alert.role = "alert";
    alert.textContent = "Действие не подтверждено. Код " + ctx.response.status + ". Проверьте актуальную карточку перед повтором.";
    location.prepend(alert);
  });
})();
