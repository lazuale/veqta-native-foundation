// Сравнение общей геометрии с согласованным HTML, а не с предыдущим продуктом.
const assert = require("node:assert/strict");
const reference = require("./fixtures/design-reference-geometry.json");

async function designGeometry(page, name, results) {
  const size = page.viewportSize();
  const expected = reference.measurements.find(row => row.name === name && row.w === size.width && row.h === size.height);
  assert.ok(expected, `Missing design reference: ${name} ${size.width}×${size.height}`);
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
      styles: [...document.styleSheets].map(sheet => new URL(sheet.href).pathname),
    };
  });
  assert.equal(actual.bodyBg, expected.bodyBg, name);
  assert.equal(actual.font, expected.font, name);
  assert.equal(actual.headingSize, expected.headingSize, name);
  // Разные системные полосы прокрутки могут менять ширину на 15 px.
  for (const [key, tolerance] of [["left", 16], ["cardLeft", 16], ["cardWidth", 24], ["navHeight", 12], ["top", 18]]) {
    assert.ok(Math.abs(actual[key] - expected[key]) <= tolerance,
      `${name} ${size.width}: ${key}: ${actual[key]} vs ${expected[key]}`);
  }
  assert.ok(actual.scrollWidth <= actual.innerWidth + 1);
  assert.equal(actual.styles.length, 2, JSON.stringify(actual.styles));
  assert.ok(actual.styles.some(url => url.endsWith("/veqta/veqta.min.css")));
  assert.ok(actual.styles.some(url => url.endsWith("/tom-select.bootstrap5.min.css")));
  results.push({name, size, expected, actual});
}
module.exports = designGeometry;
