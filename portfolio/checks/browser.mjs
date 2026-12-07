// Local Chromium verification with Node's built-in WebSocket client.
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdir, mkdtemp, readFile, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { tmpdir } from "node:os";

const [browserPath, baseArg, evidenceDir] = process.argv.slice(2);
assert(browserPath && baseArg, "Usage: node portfolio/checks/browser.mjs CHROME http://127.0.0.1:8128/site/ [SCREENSHOT_DIR]");
const base = new URL(baseArg);
assert(base.protocol === "http:" && base.hostname === "127.0.0.1");
assert(base.pathname.endsWith("/"));
const profile = await mkdtemp(join(tmpdir(), "water-portfolio-browser-"));
const browser = spawn(browserPath, [
  "--headless=new", "--disable-background-networking", "--disable-component-update",
  "--disable-sync", "--no-first-run", "--no-default-browser-check", "--no-proxy-server",
  "--disable-features=msEdgeFirstRunExperience",
  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
  "--remote-debugging-port=0", `--user-data-dir=${profile}`, "about:blank",
], { windowsHide: true, stdio: "ignore" });
let launchError;
browser.on("error", error => { launchError = error; });
let socket;

const wait = ms => new Promise(done => setTimeout(done, ms));
async function until(operation, description) {
  for (let attempt = 0; attempt < 80; attempt++) {
    if (launchError) throw launchError;
    const result = await operation();
    if (result) return result;
    await wait(125);
  }
  throw new Error(`Timed out: ${description}`);
}

try {
  const port = await until(async () => {
    if (browser.exitCode !== null) throw new Error(`Browser exited with ${browser.exitCode}`);
    const data = await readFile(join(profile, "DevToolsActivePort"), "utf8").catch(() => "");
    return data.split(/\r?\n/)[0];
  }, "CDP port");
  const endpoint = `http://127.0.0.1:${port}`;
  const target = await fetch(`${endpoint}/json/new?about:blank`, { method: "PUT" });
  assert(target.ok, "Could not open a dedicated browser tab");
  const page = await target.json();
  socket = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((done, fail) => {
    socket.addEventListener("open", done, { once: true });
    socket.addEventListener("error", fail, { once: true });
  });

  let id = 0;
  const pending = new Map();
  const errors = [];
  const requests = new Set();
  const responses = new Map();
  socket.addEventListener("message", event => {
    const data = JSON.parse(event.data);
    if (pending.has(data.id)) {
      const { done, fail, timer } = pending.get(data.id);
      clearTimeout(timer);
      pending.delete(data.id);
      if (data.error) fail(new Error(data.error.message)); else done(data.result);
    }
    if (data.method === "Runtime.exceptionThrown") errors.push(data.params.exceptionDetails.text);
    if (data.method === "Runtime.consoleAPICalled" && data.params.type === "error") {
      errors.push(data.params.args.map(arg => arg.value).join(" "));
    }
    if (data.method === "Network.requestWillBeSent") requests.add(data.params.request.url);
    if (data.method === "Network.responseReceived") {
      const { url, status } = data.params.response;
      responses.set(url, status);
    }
  });

  function send(method, params = {}) {
    return new Promise((done, fail) => {
      const idForCall = ++id;
      const timer = setTimeout(() => {
        pending.delete(idForCall);
        fail(new Error(`CDP timeout: ${method}`));
      }, 10_000);
      pending.set(idForCall, { done, fail, timer });
      socket.send(JSON.stringify({ id: idForCall, method, params }));
    });
  }

  async function run(expression) {
    const result = await send("Runtime.evaluate", { expression, returnByValue: true });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.exception?.description);
    return result.result.value;
  }

  async function pageAt(path) {
    const url = new URL(path, base);
    const navigation = await send("Page.navigate", { url: url.href });
    assert(!navigation.errorText, `${url.href}: ${navigation.errorText}`);
    await until(() => run(`location.href === ${JSON.stringify(url.href)} && document.readyState === "complete"`), url.href);
  }

  async function viewport(width, height, mobile = false) {
    await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile });
    await send("Emulation.setTouchEmulationEnabled", { enabled: mobile });
  }

  async function shot(name) {
    if (!evidenceDir) return;
    const { data } = await send("Page.captureScreenshot", { format: "png" });
    await mkdir(evidenceDir, { recursive: true });
    await writeFile(resolve(evidenceDir, `${name}.png`), Buffer.from(data, "base64"));
  }

  async function key(key, code, virtual) {
    for (const type of ["keyDown", "keyUp"]) {
      const text = type === "keyDown" && key === " " ? " " : undefined;
      await send("Input.dispatchKeyEvent", { type, key, code, windowsVirtualKeyCode: virtual, text });
    }
  }

  const fits = () => run("document.documentElement.scrollWidth <= innerWidth");
  const click = selector => run(`document.querySelector(${JSON.stringify(selector)}).click()`);
  const choose = (selector, value) => run(`{
    const select = document.querySelector(${JSON.stringify(selector)});
    select.value = ${JSON.stringify(value)};
    select.dispatchEvent(new Event("change", { bubbles: true }));
  }`);

  await send("Page.enable");
  await send("Runtime.enable");
  await send("Network.enable");
  await send("Network.setCacheDisabled", { cacheDisabled: true });
  await viewport(1440, 980);
  await pageAt("./");
  await key("Tab", "Tab", 9);
  assert.equal(await run("document.activeElement.textContent"), "Skip to content");
  assert(await run("getComputedStyle(document.activeElement).outlineStyle === 'solid'"));
  await key("Enter", "Enter", 13);
  assert.equal(await run("location.hash"), "#main");
  await pageAt("./");
  assert(await fits());
  await shot("case-study-desktop");
  assert.match(await run("document.querySelector('.intro').textContent"), /reporting and decisions/);
  assert.deepEqual(await run("[...document.querySelectorAll('.tech-strip li')].map(item => item.textContent)"), ["Python", "SQL", "PostgreSQL", "dbt Core", "Apache Airflow", "Docker"]);
  await click(".actions a[href='#motivation']");
  assert.match(await run("document.querySelector(':target').textContent"), /internship at Terrasoft/);
  assert.equal(await run("document.querySelectorAll('#architecture .flow-stages li').length"), 4);
  await click(".decision details summary");
  assert(await run("document.querySelector('.decision details').open"));
  await pageAt("methods/#source-map");
  assert.match(await run("document.querySelector(':target').textContent"), /warehouse\/loader\.py[\s\S]*analytics\/release\.py/);
  assert.match(await run("document.querySelector('#orchestration').textContent"), /exit 124/);
  assert.match(await run("document.querySelector('#recovery').textContent"), /900 historical manifests/);

  await pageAt("demo/");
  await until(() => run("!document.querySelector('[data-quality-control]').hidden"), "quality controls");
  assert.equal(await run("document.querySelector('[data-release-view]:not([hidden])').id"), "release-overlap");
  await shot("release-comparison-desktop");
  await run("document.querySelector('[data-release-button=refresh]').focus()");
  await key(" ", "Space", 32);
  await until(() => run("document.querySelector('[data-release-view]:not([hidden])').id === 'release-refresh'"), "keyboard release switch");
  assert.match(await run("document.querySelector('.count-comparison').textContent"), /86,327 → 86,367[\s\S]*86,327 → 86,327/);
  assert.equal(await run("document.querySelector('#release-refresh figure').getAttribute('aria-labelledby')"), "edge-caption");
  await run("document.querySelector('#release-refresh').scrollIntoView()");
  await shot("boundary-close-up-desktop");
  await click("[data-release-button=replay]");
  assert.equal(await run("document.querySelector('[data-release-view]:not([hidden])').id"), "release-replay");
  await click("[data-release-button=overlap]");
  assert.equal(await run("document.querySelector('[data-release-button=overlap]').getAttribute('aria-pressed')"), "true");
  await click("#release-overlap summary");
  assert(await run("document.querySelector('#release-overlap details').open"));
  for (let index = 0; index < 10; index++) {
    await choose("#series-select", String(index));
    const result = await run("document.querySelector('[data-quality-result]').textContent");
    assert.match(result, index < 6 ? /Longest interval/ : /100\.0000%.*no missing slots/);
  }
  await choose("#series-select", "0");
  assert.match(await run("document.querySelector('[data-quality-result]').textContent"), /32 missing across 9 intervals/);
  await click("[data-gap-fallback] summary");
  assert(await run("document.querySelector('[data-gap-fallback]').open"));
  for (let index = 2; index <= 4; index++) {
    await click(".trace details:not([open]) summary");
    assert.equal(await run("document.querySelectorAll('.trace details[open]').length"), index);
  }
  for (const id of ["incomplete", "revision", "stale", "duplicate", "dbt"]) {
    await choose("#scenario-select", id);
    assert.equal(await run("document.querySelector('[data-scenario]:not([hidden])').dataset.scenario"), id);
    assert.equal(await run("document.querySelectorAll('[data-scenario]:not([hidden]) [data-step]:not([hidden])').length"), 1);
    await run("document.querySelector('[data-next]').focus()");
    await key(" ", "Space", 32);
    await until(() => run("document.querySelector('[data-scenario-status]').textContent.includes('Step 2 of 3')"), "keyboard scenario step");
    await click("[data-next]");
    assert(await run("!document.querySelector('[data-scenario]:not([hidden]) [data-outcome]').hidden"));
    assert.equal(await run("document.querySelector('[data-next]').getAttribute('aria-disabled')"), "true");
    assert.equal(await run("document.querySelectorAll('[data-scenario]:not([hidden]) [aria-current=step] .state-strip > div').length"), 3);
    assert(await run("document.querySelector('[data-scenario-status] .sr-only').textContent.length > 20"));
    await click("[data-next]");
    assert.match(await run("document.querySelector('[data-scenario-status]').textContent"), /Step 3 of 3/);
    await click("[data-prev]");
    assert.match(await run("document.querySelector('[data-scenario-status]').textContent"), /Step 2 of 3/);
    await click("[data-reset]");
    assert.match(await run("document.querySelector('[data-scenario-status]').textContent"), /Step 1 of 3/);
  }
  await click("[data-scenario-link=incomplete]");
  assert.equal(await run("document.querySelector('#scenario-select').value"), "incomplete");
  assert.equal(await run("location.hash"), "#scenarios");
  const { nodes } = await send("Accessibility.getFullAXTree");
  const exposed = nodes.filter(node => !node.ignored);
  assert(exposed.some(node => node.role?.value === "status"
    && node.properties?.some(property => property.name === "live" && property.value.value === "polite")));
  assert(exposed.some(node => node.role?.value === "combobox" && node.name?.value === "Choose a scenario"));
  assert(exposed.some(node => node.name?.value?.includes("Required scope A: Terminal capture")));
  const normalRequests = [...requests].filter(url => /^(?:https?):/.test(url));
  assert(normalRequests.length >= 5 && normalRequests.every(url => url.startsWith(base.href)));
  assert([...responses.values()].every(status => status === 200));
  assert.equal(responses.get(new URL("evidence/quality.json", base).href), 200);
  assert.equal(responses.get(new URL("assets/site.css", base).href), 200);
  assert.equal(responses.get(new URL("assets/demo.mjs", base).href), 200);
  const demoBytes = await run(`[
    ...performance.getEntriesByType("navigation"),
    ...performance.getEntriesByType("resource")
  ].reduce((total, row) => total + row.encodedBodySize, 0)`);
  assert(demoBytes > 0 && demoBytes < 100 * 1024, `Initial demo payload: ${demoBytes}`);

  for (const width of [768, 390, 320]) {
    await viewport(width, 900, width < 500);
    for (const path of ["./", "demo/", "methods/"]) {
      await pageAt(path);
      assert(await fits(), `Overflow at ${width}px: ${path}`);
      if (width === 390 && path === "./") {
        assert(await run("document.querySelector('.tech-strip').getBoundingClientRect().bottom < innerHeight"));
        await shot("case-study-mobile");
      }
      if (width === 390 && path === "demo/") {
        await until(() => run("!document.querySelector('[data-quality-control]').hidden"), "mobile quality control");
        await run("document.querySelector('#releases').scrollIntoView()");
        await shot("release-comparison-mobile");
        await click("[data-release-button=refresh]");
        await run("document.querySelector('#release-refresh').scrollIntoView()");
        await shot("boundary-close-up-mobile");
        await choose("#scenario-select", "stale");
        await click("[data-next]");
        await click("[data-next]");
        await run("document.querySelector('.lab-panel').scrollIntoView()");
        await shot("stale-candidate-mobile");
      }
    }
  }
  assert.deepEqual(errors, []);
  await send("Emulation.setEmulatedMedia", {
    features: [{ name: "prefers-reduced-motion", value: "reduce" }, { name: "forced-colors", value: "active" }],
  });
  await pageAt("demo/");
  assert(await run("matchMedia('(prefers-reduced-motion: reduce)').matches && matchMedia('(forced-colors: active)').matches"));
  assert(await fits());
  await send("Emulation.setEmulatedMedia", { features: [] });

  await send("Network.setBlockedURLs", { urls: [`*${base.pathname}evidence/quality.json`] });
  await pageAt("demo/");
  await until(() => run("!document.querySelector('[data-quality-error]').hidden"), "quality error fallback");
  assert.equal(await run("document.querySelectorAll('.quality-table tbody tr').length"), 10);
  assert(await run("document.querySelector('[data-gap-fallback]').open"));
  await send("Network.setBlockedURLs", { urls: [] });

  const { identifier } = await send("Page.addScriptToEvaluateOnNewDocument", {
    source: "window.fetch = async () => new Response(JSON.stringify({ schema: 99 }));",
  });
  await pageAt("demo/?malformed");
  await until(() => run("!document.querySelector('[data-quality-error]').hidden"), "malformed data fallback");
  await send("Page.removeScriptToEvaluateOnNewDocument", { identifier });

  await send("Emulation.setScriptExecutionDisabled", { value: true });
  await send("Page.navigate", { url: new URL("demo/?fallback", base).href });
  await wait(750);
  await send("Emulation.setScriptExecutionDisabled", { value: false });
  assert.equal(await run("document.querySelectorAll('[data-release-view]:not([hidden])').length"), 3);
  assert.equal(await run("document.querySelectorAll('[data-scenario]:not([hidden])').length"), 5);
  assert(await run("document.querySelector('[data-gap-fallback]').open"));
  assert(await fits());
  const version = await (await fetch(`${endpoint}/json/version`)).json();
  console.log(`${version.Browser}: three routes; 1440/768/390/320 widths; keyboard; all release, series, trace and scenario interactions; reduced motion and forced colors; blocked, malformed and JS-disabled fallbacks; no normal-path application console errors.`);
  console.log("Recruiter and engineering navigation, exposed accessibility roles, live regions and state labels passed.");
  console.log(`Initial demo payload: ${demoBytes.toLocaleString("en-US")} encoded body bytes served over loopback.`);
} finally {
  if (socket?.readyState === WebSocket.OPEN) {
    socket.send(JSON.stringify({ id: 999999, method: "Browser.close" }));
    socket.close();
  } else {
    browser.kill();
  }
}
