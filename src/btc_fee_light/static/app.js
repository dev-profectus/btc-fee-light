const I18N = {
  pt: {
    toggle: "EN",
    offline: "sem ligação ao servidor, valores não atualizados",
    noData: ["Sem dados das taxas", "O serviço de taxas ainda não respondeu. Nada aqui é um preço real; tentamos de novo dentro de um minuto."],
    speedsTitle: "Quanto custa uma transferência normal agora?",
    est: {
      title: "Quanto custa a minha transação?",
      type: "Tipo:",
      inputs: "Entradas:",
      outputs: "Saídas:",
      types: { segwit: "SegWit (bc1q…)", taproot: "Taproot (bc1p…)", legacy: "Legacy (começa por 1…)" },
      meta: (vb) => `Tamanho estimado: ${vb} vB (assinatura simples). Uma transferência normal tem 1 entrada e 2 saídas (destino e troco).`,
      invalid: "Indica entre 1 e 500 entradas e entre 1 e 50 saídas."
    },
    consTitle: "Calculadora de Consolidação (juntar compras mensais)",
    consLabel: "Número de entradas (UTXOs):",
    scriptLabel: "Tipo de endereço:",
    scripts: {
      p2wpkh: "Native SegWit (bc1q…) — o mais comum",
      p2tr: "Taproot (bc1p…)",
      p2sh: "Nested SegWit (começa por 3…)"
    },
    consMeta: (vb, n) => `Tamanho estimado: ${vb} vB (${n} entradas → 1 saída)`,
    histTitle: "Tendência recente — últimos blocos (sat/vB)",
    stats: { min: "Mínimo", avg: "Média", max: "Máximo" },
    statsMeta: (n, vb) => `${n} amostras · custo de uma transferência de ${vb} vB ao preço atual`,
    consWhyBtn: "O que é consolidar? (explicação simples)",
    consWhyText: "Imagina a tua carteira como um bolso com moedas: se fazes 12 compras pequenas ao longo do ano, ficas com 12 moedas separadas (UTXOs). Gastá-las juntas num dia caro custa muito mais taxa. Consolidar significa enviar o teu próprio Bitcoin para ti mesmo num dia VERDE, trocando essas 12 moedas por 1 única nota grande limpa.",
    whyTitle: "Como funcionam as taxas do Bitcoin? (em 30 segundos)",
    footer: "100% read-only · zero carteiras · zero chaves privadas · dados mempool.space",
    fast: "Rápida (~10 min)", medium: "Normal (~30 min)", economy: "Económica (~1 hora)",
    lights: {
      green: ["Barato agora — ótima altura para transferir!", "As taxas da rede estão baixas. Bom momento para enviar ou consolidar compras."],
      yellow: ["Normal — razoável se precisares hoje", "A rede tem algum movimento. Se não tiveres pressa, pode ficar mais barato à noite ou ao fim de semana."],
      red: ["Caro agora — espera umas horas se puderes", "A fila da rede Bitcoin está cheia. A menos que seja urgente, aguarda pelo sinal verde."]
    },
    tips: [
      "1. A taxa NÃO depende do valor em euros: enviar 20 € ou 100.000 € paga exatamente a mesma taxa de rede.",
      "2. A cada ~10 minutos sai um bloco com espaço limitado. Nas madrugadas e fins de semana costuma ser muito mais barato.",
      "3. Se fazes compras pequenas todos os meses, aproveita os momentos VERDES para juntar tudo num único endereço (consolidação)."
    ]
  },
  en: {
    toggle: "PT-PT",
    offline: "server unreachable, figures not updated",
    noData: ["No fee data", "The fee service has not answered yet. Nothing here is a real price; retrying within a minute."],
    speedsTitle: "How much does a standard transfer cost right now?",
    est: {
      title: "How much would my transaction cost?",
      type: "Type:",
      inputs: "Inputs:",
      outputs: "Outputs:",
      types: { segwit: "SegWit (bc1q…)", taproot: "Taproot (bc1p…)", legacy: "Legacy (starts with 1…)" },
      meta: (vb) => `Estimated size: ${vb} vB (single signature). A normal transfer has 1 input and 2 outputs (recipient and change).`,
      invalid: "Enter 1 to 500 inputs and 1 to 50 outputs."
    },
    consTitle: "UTXO Consolidation Calculator (merge monthly buys)",
    consLabel: "Number of inputs (UTXOs):",
    scriptLabel: "Address type:",
    scripts: {
      p2wpkh: "Native SegWit (bc1q…) — most common",
      p2tr: "Taproot (bc1p…)",
      p2sh: "Nested SegWit (starts with 3…)"
    },
    consMeta: (vb, n) => `Estimated size: ${vb} vB (${n} inputs → 1 output)`,
    histTitle: "Recent trend — mined blocks (sat/vB)",
    stats: { min: "Min", avg: "Average", max: "Max" },
    statsMeta: (n, vb) => `${n} samples · cost of a ${vb} vB transfer at the current price`,
    consWhyBtn: "What is consolidation? (plain-language guide)",
    consWhyText: "Think of your wallet like a pocket of coins: 12 monthly buys create 12 separate coins (UTXOs). Spending many small coins together on a busy day costs far more in fees. Consolidating means sending your own Bitcoin to yourself on a GREEN day, merging those 12 small coins into 1 clean bill.",
    whyTitle: "How do Bitcoin network fees work? (30-second guide)",
    footer: "100% read-only · zero wallets · zero private keys · data from mempool.space",
    fast: "Fast (~10 min)", medium: "Normal (~30 min)", economy: "Economy (~1 hour)",
    lights: {
      green: ["Cheap right now — great time to transfer!", "Network fees are low. Ideal window to withdraw or consolidate UTXOs."],
      yellow: ["Normal — reasonable if you need it today", "Moderate network traffic. If not urgent, fees often drop overnight or on weekends."],
      red: ["Expensive right now — wait a few hours if possible", "The Bitcoin mempool is busy. Unless urgent, wait for the green light."]
    },
    tips: [
      "1. Fees do NOT depend on the euro amount: sending €20 or €100,000 costs the exact same network fee.",
      "2. A new block with limited space arrives every ~10 minutes. Quiet hours and weekends are usually much cheaper.",
      "3. If you buy small amounts regularly, use GREEN windows to merge your UTXOs cheaply into one clean output."
    ]
  }
};

let lang = "pt";
let currency = "eur";
let lastFees = null;
let offline = false;
let lastCons = null;
let lastEst = null; // null: nothing yet; false: the values typed are out of range
let lastHistory = null;

function fmtEur(v) { return `${Number(v).toFixed(2)} €`; }
function fmtUsd(v) { return `$${Number(v).toFixed(2)}`; }

function renderCards(containerId, data) {
  const t = I18N[lang];
  const tiers = [
    [t.fast, data.fast],
    [t.medium, data.medium],
    [t.economy, data.economy]
  ];
  const el = document.getElementById(containerId);
  el.innerHTML = tiers.map(([label, item]) => {
    const primary = currency === "usd" ? fmtUsd(item.usd) : fmtEur(item.eur);
    return `
    <div class="tier">
      <div class="tier-label">${label}</div>
      <div class="tier-eur">${primary}</div>
      <div class="tier-sub">${item.sats.toLocaleString()} sats · ${item.sat_per_vb} sat/vB</div>
    </div>
  `;
  }).join("");
}

function renderSparkline(history) {
  const svg = document.getElementById("spark");
  if (!history || history.length < 2) {
    svg.innerHTML = `<text x="12" y="46" fill="#8fa1bc" font-size="13">Collecting samples...</text>`;
    return;
  }
  const vals = history.map(h => h.fastest_sat_vb);
  const min = Math.min(...vals);
  const max = Math.max(...vals, min + 1);
  const latest = vals[vals.length - 1];
  const coords = vals.map((v, i) => {
    const x = (i / (vals.length - 1)) * 560 + 20;
    const y = 66 - ((v - min) / (max - min)) * 46;
    return [x, y];
  });
  const pts = coords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
  const area = `20,70 ${pts} 580,70`;
  const [lx, ly] = coords[coords.length - 1];
  svg.innerHTML = `
    <polygon fill="rgba(247,147,26,0.14)" points="${area}" />
    <polyline fill="none" stroke="#f7931a" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" points="${pts}" />
    <circle cx="${lx.toFixed(1)}" cy="${ly.toFixed(1)}" r="4.5" fill="#f7931a" />
    <text x="10" y="14" fill="#8fa1bc" font-size="11">max ${max} sat/vB</text>
    <text x="10" y="81" fill="#8fa1bc" font-size="11">min ${min} sat/vB</text>
    <text x="588" y="14" text-anchor="end" fill="#e8eef7" font-size="11" font-weight="700">now ${latest} sat/vB</text>
  `;
}

function renderStats(data) {
  const t = I18N[lang];
  const row = document.getElementById("histStats");
  const meta = document.getElementById("histStatsMeta");
  row.replaceChildren();
  meta.textContent = "";
  const stats = data && data.stats;
  if (!stats || !stats.count) return;
  for (const key of ["min", "avg", "max"]) {
    const fiat = stats.fiat[key];
    const pill = document.createElement("span");
    pill.className = "pill";
    const value = document.createElement("strong");
    value.textContent = `${stats[`${key}_sat_vb`]} sat/vB`;
    const price = currency === "usd" ? fmtUsd(fiat.usd) : fmtEur(fiat.eur);
    pill.append(`${t.stats[key]} `, value, ` · ${price}`);
    row.append(pill);
  }
  meta.textContent = t.statsMeta(stats.count, data.standard_vbytes);
}

function renderAll() {
  const t = I18N[lang];
  document.getElementById("langBtn").textContent = t.toggle;
  document.getElementById("currBtn").textContent = currency === "eur" ? "USD" : "EUR";
  document.getElementById("speedsTitle").textContent = t.speedsTitle;
  document.getElementById("estTitle").textContent = t.est.title;
  document.getElementById("estTypeLabel").textContent = t.est.type;
  document.getElementById("estInputsLabel").textContent = t.est.inputs;
  document.getElementById("estOutputsLabel").textContent = t.est.outputs;
  for (const opt of document.getElementById("estType").options) {
    opt.textContent = t.est.types[opt.value];
  }
  document.getElementById("consTitle").textContent = t.consTitle;
  document.getElementById("consLabel").textContent = t.consLabel;
  document.getElementById("scriptLabel").textContent = t.scriptLabel;
  for (const opt of document.getElementById("scriptSel").options) {
    opt.textContent = t.scripts[opt.value];
  }
  document.getElementById("consWhyBtn").textContent = t.consWhyBtn;
  document.getElementById("consWhyText").textContent = t.consWhyText;
  document.getElementById("histTitle").textContent = t.histTitle;
  document.getElementById("whyTitle").textContent = t.whyTitle;
  document.getElementById("footerText").textContent = t.footer;
  const tips = t.tips.map((x) => {
    if (currency !== "usd") return x;
    return x
      .replace("valor em euros", "valor em dólares")
      .replace("20 € ou 100.000 €", "$20 ou $100.000")
      .replace("euro amount", "dollar amount")
      .replace("€20 or €100,000", "$20 or $100,000");
  });
  document.getElementById("tipsBox").innerHTML = tips.map(x => `<p>${x}</p>`).join("");

  if (lastFees && lastFees.mode === "fallback") {
    // Placeholder rates: showing them would read as "cheap right now".
    document.getElementById("lamp").className = "lamp off";
    const [h, s] = t.noData;
    document.getElementById("headline").textContent = h;
    document.getElementById("subline").textContent = s;
    for (const id of ["meta", "speedsGrid", "estGrid", "estMeta", "consGrid", "consMeta"]) {
      const el = document.getElementById(id);
      el.textContent = "";
      el.innerHTML = "";
    }
    renderSparkline(lastFees.history);
  } else if (lastFees) {
    const lamp = document.getElementById("lamp");
    lamp.className = "lamp " + lastFees.light;
    const [h, s] = t.lights[lastFees.light] || t.lights.yellow;
    document.getElementById("headline").textContent = h;
    document.getElementById("subline").textContent = s;
    const btcPrice = currency === "usd" ? `$${Number(lastFees.btc_usd).toLocaleString()}` : `${Number(lastFees.btc_eur).toLocaleString()} €`;
    document.getElementById("meta").textContent =
      `BTC ≈ ${btcPrice} · ${lastFees.standard_vbytes} vB · ${lastFees.mode}`;
    renderCards("speedsGrid", lastFees);
    renderSparkline(lastFees.history);
  }
  if (offline) {
    const meta = document.getElementById("meta");
    meta.textContent = [lastFees && lastFees.mode !== "fallback" ? meta.textContent : "", t.offline]
      .filter(Boolean)
      .join(" · ");
  }
  renderStats(lastHistory);
  if (lastEst === false) {
    document.getElementById("estGrid").innerHTML = "";
    document.getElementById("estMeta").textContent = t.est.invalid;
  } else if (lastEst && lastFees?.mode !== "fallback") {
    renderCards("estGrid", lastEst);
    document.getElementById("estMeta").textContent =
      t.est.meta(Number(lastEst.vbytes).toLocaleString());
  }
  if (lastCons && lastFees?.mode !== "fallback") {
    renderCards("consGrid", lastCons);
    document.getElementById("consMeta").textContent =
      t.consMeta(Number(lastCons.vbytes).toLocaleString(), lastCons.inputs);
  }
}

let consSeq = 0;

async function fetchJson(url) {
  const r = await fetch(url);
  if (!r.ok) throw new Error(`HTTP ${r.status} for ${url}`);
  return r.json();
}

let estSeq = 0;

async function loadEstimate() {
  const seq = ++estSeq;
  const inputs = Number(document.getElementById("estInputs").value);
  const outputs = Number(document.getElementById("estOutputs").value);
  const fits = (n, max) => Number.isInteger(n) && n >= 1 && n <= max;
  if (!fits(inputs, 500) || !fits(outputs, 50)) {
    lastEst = false;
    renderAll();
    return;
  }
  const type = encodeURIComponent(document.getElementById("estType").value);
  try {
    const data = await fetchJson(`/api/estimate?type=${type}&inputs=${inputs}&outputs=${outputs}`);
    if (seq !== estSeq) return; // a newer value was requested meanwhile
    lastEst = data;
    renderAll();
  } catch (err) {
    console.warn("Transaction estimate unavailable:", err);
  }
}

async function loadConsolidation(inputs) {
  const seq = ++consSeq;
  const scriptType = document.getElementById("scriptSel").value;
  const query = `inputs=${encodeURIComponent(inputs)}&script_type=${encodeURIComponent(scriptType)}`;
  try {
    const data = await fetchJson(`/api/consolidate?${query}`);
    if (seq !== consSeq) return; // a newer slider/script value was requested meanwhile
    lastCons = data;
    renderAll();
  } catch (err) {
    console.warn("Consolidation estimate unavailable:", err);
  }
}

async function refresh() {
  try {
    lastFees = await fetchJson("/api/fees");
  } catch (err) {
    console.warn("Fee refresh failed, keeping last data:", err);
    offline = true;
    renderAll();
    return;
  }
  offline = false;
  try {
    lastHistory = await fetchJson("/api/v1/history");
  } catch (err) {
    console.warn("Fee history unavailable:", err);
  }
  await loadEstimate();
  await loadConsolidation(document.getElementById("inputsRange").value);
}

document.getElementById("currBtn").addEventListener("click", () => {
  currency = currency === "eur" ? "usd" : "eur";
  renderAll();
});
document.getElementById("langBtn").addEventListener("click", () => {
  lang = lang === "pt" ? "en" : "pt";
  renderAll();
});
document.getElementById("inputsRange").addEventListener("input", (e) => {
  document.getElementById("inputsPill").textContent = e.target.value;
  loadConsolidation(e.target.value);
});
for (const id of ["estType", "estInputs", "estOutputs"]) {
  document.getElementById(id).addEventListener("input", loadEstimate);
}
document.getElementById("scriptSel").addEventListener("change", () => {
  loadConsolidation(document.getElementById("inputsRange").value);
});

refresh();
setInterval(refresh, 60000);
