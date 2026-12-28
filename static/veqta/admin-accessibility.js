/* Keep Django Admin's native widgets; repair names on their visible controls. */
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
    // Django 6.1.4 emits help text without an id for these two widgets:
    // ReadOnlyPasswordHashWidget and the usable_password radio fieldset.
    // Bind the existing, visible description; never create empty help or
    // remove the description from the accessibility tree.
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
    // The pinned Django template always emits three column headers, while
    // nav_sidebar uses show_changelinks=False and renders two body cells.
    // Limit this correction to the native sidebar and the exact discrepancy.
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
    // Django Admin initialises Select2 after its deferred vendor scripts.
    // Observe the actual widget insertion and reapply the real field label
    // after Select2 has finished setting its generated container attributes.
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

