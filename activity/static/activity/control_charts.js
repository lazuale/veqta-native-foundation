// Сервер рассчитывает данные; Chart.js отвечает только за их представление.
(() => {
  if (!window.Chart) return;
  const theme = getComputedStyle(document.documentElement);
  const color = name => theme.getPropertyValue(name).trim();
  const dataset = (label, data, backgroundColor) => ({
    label, data, backgroundColor, borderRadius: 3
  });
  const render = (id, horizontal, labels, fields) => {
    const canvas = document.getElementById(id);
    if (!canvas) return;
    const holder = canvas.parentElement;
    // Без JavaScript или при отказе графика остаётся серверная таблица.
    try {
      const rows = JSON.parse(document.getElementById(id + "-data").textContent);
      holder.hidden = false;
      new Chart(canvas, {
        type: horizontal ? "bar" : "line",
        data: {
          labels: rows.map(row => row[labels]),
          datasets: fields.map(([label, key, shade]) =>
            horizontal
              ? dataset(label, rows.map(row => row[key]), color(shade))
              : { label, data: rows.map(row => row[key]), borderColor: color(shade), pointRadius: 2 })
        },
        options: {
          indexAxis: horizontal ? "y" : "x",
          maintainAspectRatio: false,
          animation: false,
          color: color("--bs-body-color"),
          scales: {
            [horizontal ? "x" : "y"]: {
              beginAtZero: true, ticks: { precision: 0 },
              grid: { color: color("--bs-border-color") }
            },
            [horizontal ? "y" : "x"]: {
              grid: { display: false }, ticks: { maxRotation: 0 }
            }
          },
          plugins: {
            legend: { position: "bottom", labels: { boxWidth: 10, boxHeight: 10 } }
          }
        }
      });
      holder.closest("section").querySelector("details").open = false;
    } catch (error) {
      Chart.getChart(canvas)?.destroy();
      holder.hidden = true;
      console.warn("График недоступен; данные представлены в таблице.", error);
    }
  };
  render("control-directions", true, "name", [
    ["Открыто", "opened", "--bs-primary"],
    ["Просрочено", "overdue", "--bs-warning-text-emphasis"]
  ]);
  render("control-trend", false, "label", [
    ["Регистрации", "registered", "--bs-primary"],
    ["Факты завершения", "completed", "--bs-success-text-emphasis"]
  ]);
})();
