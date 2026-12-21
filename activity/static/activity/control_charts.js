// Сервер рассчитывает данные; Chart.js отображает динамику в стиле VEQTA.
(() => {
  const canvas = document.getElementById("control-trend");
  if (!window.Chart || !canvas) return;
  const holder = canvas.parentElement;
  const fallback = document.getElementById("control-trend-fallback");
  const placeholder = document.getElementById("control-trend-placeholder");
  const theme = getComputedStyle(document.documentElement);
  const color = name => theme.getPropertyValue(name).trim();
  try {
    const rows = JSON.parse(document.getElementById("control-trend-data").textContent);
    Chart.defaults.color = color("--bs-secondary-color");
    Chart.defaults.font.family = color("--bs-font-sans-serif");
    Chart.defaults.font.size = 12;
    holder.hidden = false;
    placeholder.hidden = true;
    new Chart(canvas, {
      type: "line",
      data: {
        labels: rows.map(row => row.label),
        datasets: [
          {
            label: "Зарегистрировано",
            data: rows.map(row => row.registered),
            borderColor: color("--bs-primary"),
            backgroundColor: color("--bs-primary-bg-subtle"),
            fill: true, tension: .2, pointRadius: 2, borderWidth: 2,
          },
          {
            label: "Завершено",
            data: rows.map(row => row.completed),
            borderColor: color("--bs-success-text-emphasis"),
            tension: .2, pointRadius: 2, borderWidth: 2,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        plugins: {legend: {position: "bottom", labels: {usePointStyle: true}}},
        scales: {
          y: {
            beginAtZero: true, ticks: {precision: 0},
            grid: {color: color("--bs-border-color")},
          },
          x: {grid: {display: false}, ticks: {maxRotation: 0}},
        },
      },
    });
    fallback.open = false;
  } catch (error) {
    Chart.getChart(canvas)?.destroy();
    holder.hidden = true;
    placeholder.hidden = false;
    console.warn("График недоступен; данные представлены в таблице.", error);
  }
})();
