// Сервер рассчитывает данные; Chart.js отображает динамику.
(() => {
  const canvas = document.getElementById("control-trend");
  if (!window.Chart || !canvas) return;
  const holder = canvas.parentElement;
  const theme = getComputedStyle(document.documentElement);
  const color = name => theme.getPropertyValue(name).trim();
  try {
    const rows = JSON.parse(document.getElementById("control-trend-data").textContent);
    holder.hidden = false;
    new Chart(canvas, {
      type: "line",
      data: {
        labels: rows.map(row => row.label),
        datasets: [
          ["Регистрации", "registered", "--bs-primary"],
          ["Факты завершения", "completed", "--bs-success-text-emphasis"],
        ].map(([label, key, shade]) => ({
          label, data: rows.map(row => row[key]), borderColor: color(shade), pointRadius: 2,
        })),
      },
      options: {
        maintainAspectRatio: false,
        animation: false,
        color: color("--bs-body-color"),
        scales: {
          y: {
            beginAtZero: true, ticks: {precision: 0},
            grid: {color: color("--bs-border-color")},
          },
          x: {grid: {display: false}, ticks: {maxRotation: 0}},
        },
        plugins: {
          legend: {position: "bottom", labels: {boxWidth: 10, boxHeight: 10}},
        },
      },
    });
    holder.closest("section").querySelector("details").open = false;
  } catch (error) {
    Chart.getChart(canvas)?.destroy();
    holder.hidden = true;
    console.warn("График недоступен; данные представлены в таблице.", error);
  }
})();
