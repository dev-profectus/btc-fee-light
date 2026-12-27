// Runs static/app.js against a minimal DOM and prints what the page shows after each refresh.
// argv: path to app.js, JSON list of /api/fees answers (null = the request fails).
const fs = require("node:fs");
const vm = require("node:vm");

const [script, answers] = [process.argv[2], JSON.parse(process.argv[3])];
const element = () => ({
  className: "",
  textContent: "",
  innerHTML: "",
  value: "10",
  options: [],
  addEventListener() {},
  replaceChildren() {},
  append() {},
});
const page = {};
const tier = { eur: 1, usd: 1, sats: 141, sat_per_vb: 1 };
let fees = null;
let tick = null;
const reply = (body) => ({ ok: body !== null, status: body === null ? 502 : 200, json: async () => body });
const context = {
  console: { warn() {} },
  document: {
    getElementById: (id) => (page[id] ??= element()),
    createElement: element,
  },
  fetch: async (url) => {
    if (url === "/api/fees") return reply(fees);
    if (url === "/api/v1/history") return reply({ points: [], stats: { count: 0 } });
    return reply({ inputs: 10, vbytes: 731, fast: tier, medium: tier, economy: tier });
  },
  setInterval: (callback) => {
    tick = callback;
  },
};

const settle = () => new Promise((resolve) => setTimeout(resolve, 5));
const shown = () =>
  Object.fromEntries(
    ["lamp", "headline", "meta", "speedsGrid", "estGrid", "consGrid"].map((id) => [
      id,
      id === "lamp" ? page[id]?.className : page[id]?.textContent || page[id]?.innerHTML || "",
    ]),
  );

(async () => {
  const seen = [];
  for (const [index, answer] of answers.entries()) {
    fees = answer;
    if (index === 0) vm.runInNewContext(fs.readFileSync(script, "utf8"), context);
    else await tick();
    await settle();
    seen.push(shown());
  }
  process.stdout.write(JSON.stringify(seen));
})();
