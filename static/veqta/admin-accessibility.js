/* Сохраняем штатные виджеты Django Admin и исправляем доступные имена видимых элементов. */
(() => {
  function ensureLabelId(select) {
    const label = select.labels?.[0] ||
      (select.id && document.querySelector(
        'label[for="' + CSS.escape(select.id) + '"]'
      ));
    if (!label) return null;
    if (!label.id) label.id = select.id + "_label";
    return label.id;
  }

  function labelSelect2(root = document) {
    root.querySelectorAll("select.select2-hidden-accessible").forEach(select => {
      const labelId = ensureLabelId(select);
      if (!labelId) return;
      const selection = select.nextElementSibling?.querySelector(
        ".select2-selection"
      );
      if (!selection) return;
      if (selection.getAttribute("aria-labelledby") !== labelId) {
        selection.setAttribute("aria-labelledby", labelId);
      }
      const rendered = selection.querySelector(".select2-selection__rendered");
      if (rendered && rendered.getAttribute("aria-labelledby") !== labelId) {
        rendered.setAttribute("aria-labelledby", labelId);
      }
    });
  }

  function repairHelpIcons(root = document) {
    root.querySelectorAll(".help-tooltip[aria-label]:not([role])").forEach(icon => {
      icon.setAttribute("role", "img");
    });
  }

  function enhance(root = document) {
    labelSelect2(root);
    repairHelpIcons(root);
  }

  function repairAccountHelp() {
    // Django 6.1.4 выводит справочный текст без id для двух виджетов:
    // ReadOnlyPasswordHashWidget и группы переключателей usable_password.
    // Связываем существующее видимое описание, не создавая пустых подсказок
    // и не исключая описание из дерева доступности.
    for (const [selector, helpId] of [
      [".field-password #id_password", "id_password_helptext"],
      [".field-usable_password fieldset[aria-describedby]", "id_usable_password_helptext"],
    ]) {
      const field = document.querySelector(selector);
      const help = field?.closest(".form-row")?.querySelector(".help");
      if (!field || !help?.textContent.trim()) continue;
      const owner = document.getElementById(helpId);
      if (owner && owner !== help) continue;
      if (help.id && help.id !== helpId) continue;
      const refs = (field.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
      const obsolete = selector.includes("fieldset") ? "_helptext" : helpId;
      if (!refs.includes(obsolete)) continue;
      help.id = helpId;
      field.setAttribute("aria-describedby", [...new Set(refs.map(id => id === obsolete ? helpId : id))].join(" "));
    }
  }

  function repairSidebarHeaders() {
    // Шаблон закреплённой версии Django всегда выводит три заголовка столбцов,
    // а nav_sidebar с show_changelinks=False выводит по две ячейки в строке.
    // Исправляем только это расхождение в штатной боковой панели.
    document.querySelectorAll("#nav-sidebar .module > table").forEach(table => {
      const header = table.tHead?.rows[0];
      const rows = [...table.tBodies].flatMap(body => [...body.rows]);
      if (header?.cells.length === 3 && rows.length &&
          rows.every(row => row.cells.length === 2)) {
        header.deleteCell(2);
      }
    });
  }

  function start() {
    enhance();
    repairAccountHelp();
    repairSidebarHeaders();
    // Django Admin инициализирует Select2 после отложенных скриптов зависимостей.
    // Отслеживаем вставку виджета и снова привязываем подпись поля,
    // когда Select2 закончит задавать атрибуты созданного контейнера.
    const observer = new MutationObserver(records => {
      for (const record of records) {
        for (const node of record.addedNodes) {
          if (node.nodeType === Node.ELEMENT_NODE) enhance(node);
        }
        if (record.target instanceof Element) {
          const select = record.target.matches("select.select2-hidden-accessible")
            ? record.target
            : record.target.closest("select.select2-hidden-accessible");
          if (select) labelSelect2(select.parentElement || document);
        }
      }
    });
    observer.observe(document.documentElement, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["class", "aria-labelledby"],
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start, {once: true});
  } else {
    start();
  }
})();

