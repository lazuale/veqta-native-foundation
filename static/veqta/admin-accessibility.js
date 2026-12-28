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
      selection.setAttribute("aria-labelledby", labelId);
      const rendered = selection.querySelector(".select2-selection__rendered");
      if (rendered) rendered.setAttribute("aria-labelledby", labelId);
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

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => enhance(), {once: true});
  } else {
    enhance();
  }
})();
