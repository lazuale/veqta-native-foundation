/* Предпросмотр без сброса выбранных CSV. Подтверждение проверяется Django. */
(() => {
  const form = document.getElementById("catalog-import");
  const preview = document.getElementById("import-preview");
  const result = document.getElementById("import-result");
  if (!form || !preview || !result) return;
  let generation = 0;
  form.addEventListener("change", event => {
    if (!event.target.closest(".catalog-import-fields")) return;
    generation++;
    result.replaceChildren();
  });
  form.addEventListener("submit", async event => {
    if (event.submitter?.name === "apply") return;
    event.preventDefault();
    const version = ++generation;
    preview.disabled = true;
    result.textContent = "Проверяем комплект…";
    try {
      const response = await fetch(form.action, {
        method: "POST", body: new FormData(form), credentials: "same-origin"
      });
      const doc = new DOMParser().parseFromString(await response.text(), "text/html");
      const next = doc.getElementById("import-result");
      if (!response.ok || response.redirected || !next) throw new Error("preview");
      if (version === generation) result.replaceChildren(...next.childNodes);
    } catch {
      if (version === generation) result.textContent = "Не удалось проверить комплект. Повторите проверку.";
    } finally {
      preview.disabled = false;
    }
  });
})();
