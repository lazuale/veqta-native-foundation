// Сравнение общей геометрии с согласованным HTML, а не с предыдущим продуктом.
const assert = require("node:assert/strict");
const reference = require("./fixtures/design-reference-geometry.json");

async function designGeometry(page, name, results) {
  const size = page.viewportSize();
  const baseline = reference.measurements.find(row => row.name === name && row.w === size.width && row.h === size.height);
  assert.ok(baseline, `Missing design reference: ${name} ${size.width}×${size.height}`);
  assert.ok(!results.some(row => row.name === name && row.size.width === size.width && row.size.height === size.height), `Duplicate design comparison: ${name} ${size.width}×${size.height}`);
  const actual = await page.evaluate(() => {
    const main = document.querySelector("#main");
    const title = main.querySelector("h1");
    const card = main.querySelector(".card");
    const nav = document.querySelector(".app-navbar");
    const body = getComputedStyle(document.body);
    const rect = element => element.getBoundingClientRect();
    return {
      left: rect(title).left, top: rect(title).top, cardLeft: rect(card).left,
      cardWidth: rect(card).width, navHeight: rect(nav).height, bodyBg: body.backgroundColor,
      font: body.fontSize, headingSize: getComputedStyle(title).fontSize,
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: innerWidth,
      cardOwnerWidth: main.querySelector("[data-card-layout]")?.parentElement.getBoundingClientRect().width,
      styles: [...document.styleSheets].map(sheet => new URL(sheet.href).pathname),
    };
  });
  // Только явно переработанные формы P2 заменяют прежнюю ширину 900 px.
  // Для остальных размеров и экранов сохраняется прежний эталон сравнения.
  const expected = {...baseline};
  if (["new-work", "new-document"].includes(name)) {
    assert.ok(actual.cardOwnerWidth > 0, "P2 responsive grid must exist");
    const fraction = size.width >= 1400 ? 9 / 12 : size.width >= 1200 ? 10 / 12 : 1;
    expected.cardWidth = actual.cardOwnerWidth * fraction;
  }
  assert.equal(actual.bodyBg, expected.bodyBg, name);
  assert.equal(actual.font, expected.font, name);
  assert.equal(actual.headingSize, expected.headingSize, name);
  // Разные системные полосы прокрутки могут менять ширину на 15 px.
  for (const [key, tolerance] of [["left", 16], ["cardLeft", 16], ["cardWidth", ["new-work", "new-document"].includes(name) ? 1 : 24], ["navHeight", 12], ["top", 18]]) {
    assert.ok(Math.abs(actual[key] - expected[key]) <= tolerance,
      `${name} ${size.width}: ${key}: ${actual[key]} vs ${expected[key]}`);
  }
  assert.ok(actual.scrollWidth <= actual.innerWidth + 1);
  const coreStyles = actual.styles.filter(path => path !== "/static/veqta/accessibility.css");
  assert.deepEqual(coreStyles, ["/static/veqta/veqta.min.css"]);
  assert.ok(actual.styles.includes("/static/veqta/accessibility.css"),
    "WCAG accessibility stylesheet must be loaded after the core theme");
  // Прозрачная шапка при прокрутке накладывает текст строк на подписи столбцов.
  const stickyHeaders = await page.locator("thead.sticky-top").evaluateAll(headers =>
    headers.map(header => getComputedStyle(header).backgroundColor));
  assert.ok(stickyHeaders.every(color => color !== "rgba(0, 0, 0, 0)" && color !== "transparent"),
    `Transparent sticky header: ${name} ${size.width}`);
  // В реестрах размеры и сжатие задают общие утилиты Bootstrap.
  if (["works", "documents", "workwear"].includes(name)) {
    const registry = await page.evaluate(() => {
      const main = document.querySelector(".registry-page");
      const section = main.querySelector(":scope > section");
      const card = section.querySelector(":scope > .card");
      const table = card.querySelector(".registry-table");
      return {
        minimumHeights: [main, section, card].map(element => getComputedStyle(element).minHeight),
        fixedChildren: [...card.children].filter(element => element !== table).map(element => getComputedStyle(element).flexShrink),
        overflow: [getComputedStyle(table).overflowX, getComputedStyle(table).overflowY]
      };
    });
    assert.deepEqual(registry.minimumHeights, ["0px", "0px", "0px"]);
    assert.ok(registry.fixedChildren.length > 0 && registry.fixedChildren.every(value => value === "0"));
    assert.deepEqual(registry.overflow, ["auto", "auto"]);
  }
  // Реестр работ: измерения того же HTML-референса при стандартном desktop zoom.
  // Проверяем компоненты и порядок, а не только размеры оболочки.
  if (name === "works") {
    const components = await page.evaluate(() => {
      const height = selector => document.querySelector(selector).getBoundingClientRect().height;
      const style = selector => getComputedStyle(document.querySelector(selector));
      const quicks = [...document.querySelectorAll('nav[aria-label="Быстрые фильтры"] .btn')];
      return {
        tabs: height(".tabs-line"),
        search: height(".filter-panel .input-group"),
        toolbar: height(".filter-panel > .d-flex"),
        quick: height('nav[aria-label="Быстрые фильтры"]'),
        quickButton: quicks[0].getBoundingClientRect().height,
        quickLabels: quicks.map(el => el.textContent.trim()),
        searchBorders: [style(".input-group-text").borderRightWidth, style("#id_q").borderLeftWidth],
        tableHeader: height(".registry-table thead"),
        tableLayout: style(".registry-table table").tableLayout,
        filterCollapsed: style("#work-filters").display === "none",
        menuClosed: style("[data-dropdown-fallback], .app-navbar .dropdown-menu").display === "none",
        hasResetInToolbar: !!document.querySelector(".filter-panel > .d-flex a"),
      };
    });
    for (const [key, value] of Object.entries({
      tabs: 41.78125, search: 38, toolbar: 71.65625, quick: 49,
      quickButton: 32, tableHeader: 39.8125,
    })) {
      assert.ok(Math.abs(components[key] - value) <= 1.1,
        `works ${size.width}: ${key}: ${components[key]} vs ${value}`);
    }
    assert.deepEqual(components.quickLabels, [
      "Все сроки", "Просрочено", "На сегодня", "Ожидают ответа",
      "Не назначены", "Требуют внимания", "Без срока",
    ]);
    assert.deepEqual(components.searchBorders, ["0px", "0px"]);
    assert.equal(components.tableLayout, "auto");
    assert.ok(components.filterCollapsed && components.menuClosed);
    assert.equal(components.hasResetInToolbar, false);
    actual.components = components;
  }
  if (name === "control") {
    const components = await page.evaluate(() => {
      const rect = selector => document.querySelector(selector).getBoundingClientRect();
      const height = selector => rect(selector).height;
      const gap = (a, b) => rect(b).top - rect(a).bottom;
      const metricLabels = [...document.querySelectorAll(".metric-link .small")].map(el => el.textContent.trim());
      const metricColors = [...document.querySelectorAll(".metric-link .fs-1")].map(el => getComputedStyle(el).color);
      const columns = selector => [...document.querySelectorAll(selector)].map(el => el.textContent.trim());
      const filter = document.querySelector(".control-filter");
      const filterStyle = getComputedStyle(filter);
      const rowHeights = [];
      for (const el of filter.children) {
        const box = el.getBoundingClientRect();
        const middle = (box.top + box.bottom) / 2;
        const row = rowHeights.find(item => Math.abs(item.middle - middle) < 1);
        if (row) row.height = Math.max(row.height, box.height);
        else rowHeights.push({middle, height: box.height});
      }
      return {
        heading: height(".page-heading"), filter: height(".control-filter"),
        filterPadding: [filterStyle.paddingTop, filterStyle.paddingBottom],
        filterGap: filterStyle.rowGap,
        filterRows: rowHeights.map(row => row.height),
        selectHeights: [...filter.querySelectorAll("select")].map(el => el.getBoundingClientRect().height),
        metric: height(".metric-link"), quick: height(".control-quick"),
        chartHeader: height("#control-directions .card-header"),
        canvas: height("#control-trend"), progress: height("#control-directions .progress"),
        overdueHeader: height("#control-overdue .card-header"),
        panelDifference: height("#control-directions") - height("#control-dynamics"),
        gaps: [
          gap(".page-heading", ".control-filter"),
          gap(".control-filter", ".metric-link"),
          gap(".metric-link", ".control-quick"),
          gap(".control-quick", "#control-directions"),
          gap("#control-directions", "#control-overdue"),
        ],
        metricLabels, metricColors,
        quickLabels: [...document.querySelectorAll(".control-quick a")].map(el => el.textContent.trim().split(" · ")[0]),
        overdueColumns: columns("#control-overdue thead th"),
        requestColumns: columns("#control-requests thead th"),
        waitingFocus: new URL(document.querySelectorAll(".metric-link a")[2].href).searchParams.get("focus")
      };
    });
    for (const [key, value] of Object.entries({
      heading: 54.21875, metric: 91.5, quick: 32, chartHeader: 79.53125,
      canvas: 255, progress: 7, overdueHeader: 65, panelDifference: 0,
    })) {
      assert.ok(Math.abs(components[key] - value) <= 1.1,
        `control ${size.width}: ${key}: ${components[key]} vs ${value}`);
    }
    // Собственная ширина штатных элементов и значений справочника зависит от ОС.
    // Сверяем отступы и высоту элементов с эталоном; допускаем не более двух строк.
    assert.deepEqual(components.filterPadding, ["16px", "16px"]);
    assert.equal(components.filterGap, "8px");
    assert.ok(components.selectHeights.every(value => Math.abs(value - 38) <= 1.1));
    assert.ok(components.filterRows.length <= (size.width === 1024 ? 2 : 1),
      `control ${size.width}: filter rows ${JSON.stringify(components.filterRows)}`);
    assert.ok(Math.abs(components.filterRows[0] - 38.65625) <= 1.1);
    const expectedFilterHeight = 34 + components.filterRows.reduce((a, b) => a + b, 0) + 8 * (components.filterRows.length - 1);
    assert.ok(Math.abs(components.filter - expectedFilterHeight) <= 1.1,
      `control ${size.width}: filter ${components.filter} vs ${expectedFilterHeight}`);
    assert.ok(components.gaps.every(value => Math.abs(value - 16) <= 1.1));
    assert.deepEqual(components.metricLabels, ["Открытые работы", "Просрочено", "Ожидают ответа", "Не назначено"]);
    assert.notEqual(components.metricColors[0], components.metricColors[1]);
    assert.notEqual(components.metricColors[0], components.metricColors[2]);
    assert.deepEqual(components.quickLabels, ["Срок сегодня", "Требуют внимания", "Без срока"]);
    assert.deepEqual(components.overdueColumns, ["Работа", "Ответственный", "Срок"]);
    assert.deepEqual(components.requestColumns, ["Запрос", "Работа", "Срок"]);
    assert.equal(components.waitingFocus, "waiting");
    actual.components = components;
  }
  const widthClasses = {
    request: ["w-3rem", "w-35", null, "w-29"]
  }[name];
  if (widthClasses) {
    const selector = name === "request" ? ".workwear-composition col" : ".registry-table thead th";
    const columns = await page.locator(selector).evaluateAll(elements =>
      elements.map(element => [...element.classList].find(value => /^w-/.test(value)) || null)
    );
    assert.deepEqual(columns, widthClasses, name + " width utilities");
  }
  results.push({name, size, expected, actual});
}
module.exports = designGeometry;
