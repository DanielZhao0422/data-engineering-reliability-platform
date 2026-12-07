const number = new Intl.NumberFormat("en-US");
const percent = new Intl.NumberFormat("en-US", {
  style: "percent",
  minimumFractionDigits: 4,
  maximumFractionDigits: 4,
});

const releaseControls = document.querySelector("[data-release-controls]");
const releaseButtons = [...releaseControls.querySelectorAll("button")];
const releaseViews = [...document.querySelectorAll("[data-release-view]")];
const releaseStatus = document.querySelector("[data-release-status]");

function showReleaseView(name, announce) {
  for (const button of releaseButtons) {
    button.setAttribute("aria-pressed", String(button.dataset.releaseButton === name));
  }
  for (const panel of releaseViews) {
    panel.hidden = panel.dataset.releaseView !== name;
    if (!panel.hidden && announce) {
      releaseStatus.textContent = panel.querySelector("h3").textContent;
    }
  }
}

for (const button of releaseButtons) {
  button.addEventListener("click", () => showReleaseView(button.dataset.releaseButton, true));
}
showReleaseView("overlap", false);
releaseControls.hidden = false;

const scenarioPicker = document.querySelector("[data-scenario-picker]");
const scenarioSelect = document.querySelector("#scenario-select");
const scenarioActions = document.querySelector("[data-scenario-actions]");
const scenarioStatus = document.querySelector("[data-scenario-status]");
const previous = document.querySelector("[data-prev]");
const next = document.querySelector("[data-next]");
const reset = document.querySelector("[data-reset]");
const scenarios = [...document.querySelectorAll("[data-scenario]")];
let step = 0;

function drawScenario() {
  for (const scenario of scenarios) {
    scenario.hidden = scenario.dataset.scenario !== scenarioSelect.value;
    if (scenario.hidden) continue;
    const steps = [...scenario.querySelectorAll("[data-step]")];
    const isFinal = step === steps.length - 1;
    steps.forEach((item, index) => {
      item.hidden = index !== step;
      if (index === step) {
        item.setAttribute("aria-current", "step");
      } else {
        item.removeAttribute("aria-current");
      }
    });
    scenario.querySelector("[data-outcome]").hidden = !isFinal;
    previous.setAttribute("aria-disabled", String(step === 0));
    next.setAttribute("aria-disabled", String(isFinal));
    reset.setAttribute("aria-disabled", String(step === 0));
    const current = steps[step];
    const spokenState = document.createElement("span");
    spokenState.className = "sr-only";
    spokenState.textContent = [...current.querySelectorAll(".state-strip > div")]
      .map(item => `${item.querySelector("dt").textContent}: ${item.querySelector("dd").textContent}`)
      .join(". ");
    const stage = `Step ${step + 1} of ${steps.length} · ${current.querySelector("strong").textContent}`;
    scenarioStatus.replaceChildren(stage, " ", spokenState);
  }
}

function restartScenario() {
  step = 0;
  drawScenario();
}

scenarioSelect.addEventListener("change", restartScenario);
for (const [button, move] of [[previous, -1], [next, 1], [reset, 0]]) {
  button.addEventListener("click", () => {
    if (button.getAttribute("aria-disabled") === "true") return;
    step = move ? step + move : 0;
    drawScenario();
  });
}
for (const link of document.querySelectorAll("[data-scenario-link]")) {
  link.addEventListener("click", () => {
    scenarioSelect.value = link.dataset.scenarioLink;
    restartScenario();
  });
}
restartScenario();
scenarioPicker.hidden = false;
scenarioActions.hidden = false;

function checkedSeries(data) {
  const sampleTime = /^2026-\d{2}-\d{2}T\d{2}:[0-5]\dZ$/;
  if (data?.schema !== 2 || data.evidence !== "recorded-historical-grid"
      || !Array.isArray(data.series) || data.series.length !== 10) {
    throw new Error("Unexpected quality dataset");
  }
  let numeric = 0;
  let intervals = 0;
  const seen = new Set();
  for (const row of data.series) {
    if (typeof row?.label !== "string" || !row.label.trim() || row.label.length > 80
        || typeof row.stationId !== "string" || !/^\d{8}$/.test(row.stationId)
        || seen.has(row.stationId) || row.expected !== 8640
        || !Number.isInteger(row.numeric) || row.numeric < 0 || row.numeric > row.expected
        || !Number.isInteger(row.intervals) || row.intervals < 0
        || row.intervals > row.expected - row.numeric) {
      throw new Error("Invalid series counts");
    }
    seen.add(row.stationId);
    if (row.intervals) {
      const gap = row.example;
      if (!gap || !sampleTime.test(gap.start) || !sampleTime.test(gap.end)
          || !Number.isInteger(gap.slots) || gap.slots < 1
          || gap.slots > row.expected - row.numeric
          || Date.parse(gap.end) - Date.parse(gap.start) !== gap.slots * 900_000) {
        throw new Error("Invalid gap");
      }
    } else if (row.example !== null || row.numeric !== row.expected) {
      throw new Error("Unexpected gap");
    }
    numeric += row.numeric;
    intervals += row.intervals;
  }
  if (numeric !== 86327 || intervals !== 29) throw new Error("Unexpected grid totals");
  return data.series;
}

async function startQuality() {
  const response = await fetch(new URL("../evidence/quality.json", import.meta.url));
  if (!response.ok) throw new Error("Quality fetch failed");
  const series = checkedSeries(await response.json());
  const select = document.querySelector("#series-select");
  const result = document.querySelector("[data-quality-result]");
  for (const [index, row] of series.entries()) {
    select.add(new Option(row.label, String(index)));
  }
  const displayTime = value => value.replace("T", " ").replace("Z", "");
  function showSeries() {
    const row = series[Number(select.value)];
    const station = document.createElement("p");
    station.className = "station-result";
    station.textContent = `${row.label} · USGS ${row.stationId}`;
    const completeness = document.createElement("strong");
    completeness.textContent = percent.format(row.numeric / row.expected);
    const counts = document.createElement("p");
    const missing = row.expected - row.numeric;
    counts.textContent = `${number.format(row.numeric)} of ${number.format(row.expected)} numeric slots. ${missing} missing across ${row.intervals} ${row.intervals === 1 ? "interval" : "intervals"}.`;
    const detail = document.createElement("p");
    const gap = row.example;
    detail.textContent = gap
      ? `Longest interval: ${displayTime(gap.start)} to ${displayTime(gap.end)} UTC (end excluded), ${gap.slots} missing ${gap.slots === 1 ? "slot" : "slots"}.`
      : "This series had no missing slots in the original 90-day window.";
    result.replaceChildren(station, completeness, counts, detail);
  }
  select.addEventListener("change", showSeries);
  showSeries();
  document.querySelector("[data-gap-fallback]").open = false;
  document.querySelector("[data-quality-control]").hidden = false;
}

startQuality().catch(() => {
  document.querySelector("[data-quality-error]").hidden = false;
});
