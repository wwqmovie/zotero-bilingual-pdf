/* global Zotero, Services, ChromeUtils, Cc, Ci, IOUtils, PathUtils, APP_SHUTDOWN */
"use strict";

const PLUGIN = "bilingual-paper@local.zotero";
const PANE = "zotero-prefpane-bilingual-paper";
const PREF = "extensions.bilingualPaper.";
const VAULT = "chrome://bilingual-paper";
const activeItems = new Set();
const processes = new Set();
let rootURI, menuID, stopping, lastBatch;

const getPref = (name) => Zotero.Prefs.get(PREF + name, true);
const setPref = (name, value) => Zotero.Prefs.set(PREF + name, value, true);
const defaultEndpoint = "https://api.openai.com/v1";
const defaultModel = "gpt-4.1-mini";
const providers = new Map([
  [defaultEndpoint, { label: "OpenAI", model: defaultModel }],
  ["https://api.deepseek.com", { label: "DeepSeek", model: "deepseek-flash" }],
]);

function profileModels() {
  const models = new Map(Array.from(providers, ([base, provider]) => [base, provider.model]));
  let saved;
  try { saved = JSON.parse(getPref("profiles") || "[]"); } catch {}
  if (Array.isArray(saved)) {
    for (const entry of saved) {
      if (Array.isArray(entry) && entry.length === 2 && entry.every(value => typeof value === "string")) {
        models.set(entry[0], entry[1]);
      }
    }
  }
  const active = getPref("endpoint");
  if (active) models.set(active, getPref("model") || models.get(active) || defaultModel);
  return models;
}

function providerLabel(base) {
  return providers.get(base)?.label || base.replace(/^https?:\/\//, "");
}

function normalizeEndpoint(value) {
  let url;
  try { url = new (Zotero.getMainWindow().URL)(String(value).trim()); }
  catch { throw new Error("请输入完整的 API 地址。"); }
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (url.protocol !== "https:" && !(url.protocol === "http:" && local)) {
    throw new Error("远程 API 请使用 HTTPS。本机接口可使用 http://127.0.0.1 或 localhost。");
  }
  if (url.username || url.password || url.search || url.hash) {
    throw new Error("请填写 API 基础地址，并在密钥框中填写密钥。");
  }
  const path = url.pathname.replace(/\/+$/, "").replace(/\/chat\/completions$/, "");
  return url.origin + path;
}

async function savedLogin(baseURL) {
  return (await Services.logins.searchLoginsAsync({ origin: VAULT, httpRealm: baseURL }))[0];
}

function jobSettings(baseURL, model, key) {
  model = model.trim();
  if (!model) throw new Error("请填写模型名称。");
  const local = /^https?:\/\/(?:localhost|127\.0\.0\.1|\[::1\])(?=[:/]|$)/.test(baseURL);
  if (!key && !local) throw new Error("请在「编辑 → 设置 → 全文双语 PDF」填写 " + providerLabel(baseURL) + " 的 API 密钥。");
  return { baseURL, model, key: key || "local" };
}

async function saveSettings(base, model, key, test = false) {
  const baseURL = normalizeEndpoint(base);
  key = key.trim();
  const previous = await savedLogin(baseURL);
  const settings = jobSettings(baseURL, model, key || previous?.password);
  if (test) await withJobDirectory(work => runEngine(work, { ...settings, action: "test" }));
  if (key) {
    const login = Cc["@mozilla.org/login-manager/loginInfo;1"].createInstance(Ci.nsILoginInfo);
    login.init(VAULT, null, baseURL, "api", key, "", "");
    if (previous) await Services.logins.modifyLogin(previous, login);
    else await Services.logins.addLoginAsync(login);
  }
  const models = profileModels();
  models.set(baseURL, settings.model);
  setPref("profiles", JSON.stringify(Array.from(models)));
  setPref("endpoint", baseURL);
  setPref("model", settings.model);
}

async function credentials() {
  const baseURL = normalizeEndpoint(getPref("endpoint") || defaultEndpoint);
  const login = await savedLogin(baseURL);
  return jobSettings(baseURL, getPref("model") || defaultModel, login?.password);
}

async function pythonPath() {
  const local = Services.env.get("LOCALAPPDATA");
  const home = Services.env.get("USERPROFILE");
  const roots = [];
  if (home) roots.push(PathUtils.join(home, ".zotero-bilingual-pdf", "engine"));
  if (local) roots.push(PathUtils.join(local, "ZoteroBilingualPDF", "engine"));
  for (const root of roots) {
    const file = PathUtils.join(root, "2.10.2", "pdf2zh", "runtime", "python.exe");
    if (await IOUtils.exists(file)) return file;
  }
  throw new Error("Zotero 无法访问本地翻译引擎。请运行插件附带的 install-engine.ps1，将引擎安装到当前用户主目录后重试。");
}

async function withJobDirectory(callback) {
  const dir = Zotero.getTempDirectory().clone();
  dir.append("bilingual-paper");
  dir.createUnique(Ci.nsIFile.DIRECTORY_TYPE, 0o700);
  try { return await callback(dir.path); }
  finally {
    try { await IOUtils.remove(dir.path, { recursive: true, ignoreAbsent: true }); }
    catch { Zotero.debug("全文双语 PDF：临时工作目录稍后可清理。"); }
  }
}

async function runEngine(work, options, progress = () => {}) {
  const python = await pythonPath();
  const script = PathUtils.join(work, "worker.py");
  await IOUtils.writeUTF8(script, Zotero.File.getContentsFromURL(rootURI + "worker.py"));
  await IOUtils.writeUTF8(PathUtils.join(work, "paper_tables.py"), Zotero.File.getContentsFromURL(rootURI + "paper_tables.py"));
  const { Subprocess } = ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
  // GUI launches on Windows can have no usable inherited stderr handle.
  const proc = await Subprocess.call({ command: python, arguments: ["-u", script], workdir: work, stderr: "pipe" });
  processes.add(proc);
  let result, error, diagnostic;
  async function readLines(pipe, onLine) {
    let pending = "";
    for (;;) {
      let chunk;
      try { chunk = await pipe.readString(); }
      catch (e) {
        if (e.errorCode === Subprocess.ERROR_END_OF_FILE) break;
        throw e;
      }
      if (!chunk) break;
      const lines = (pending + chunk).split("\n");
      pending = lines.pop();
      for (const line of lines) onLine(line.trim());
    }
    if (pending.trim()) onLine(pending.trim());
  }
  function consume(line) {
    if (!line.startsWith("{")) return;
    const message = JSON.parse(line);
    if (message.type === "progress") progress(message);
    if (message.type === "error") error = String(message.message);
    if (message.type === "result") result = message;
  }
  async function sendJob() {
    try {
      await proc.stdin.write(JSON.stringify({ ...options, work }) + "\n");
      await proc.stdin.close();
    } catch (e) {
      // A child which has exited may already have closed stdin. Its reply or
      // exit status below contains the reason, including structured API errors.
      if (e.errorCode !== Subprocess.ERROR_END_OF_FILE) throw e;
    }
  }
  try {
    const [{ exitCode }] = await Promise.all([proc.wait(), readLines(proc.stdout, consume),
      readLines(proc.stderr, line => {
        // Only classify recognizable startup errors. SDK tracebacks may contain credentials.
        if (/^ModuleNotFoundError:/.test(line)) diagnostic = "缺少引擎组件";
        if (/^ImportError:|DLL load failed/i.test(line)) diagnostic = "无法加载引擎组件";
        if (/^Fatal Python error:/.test(line)) diagnostic = "Python 运行时未能启动";
        if (/^PermissionError:/.test(line)) diagnostic = "无法访问引擎文件";
      }), sendJob()]);
    if (error) throw new Error(error);
    if (exitCode !== 0 || !result) {
      const code = Math.abs(exitCode) > 65535 ? "0x" + (exitCode >>> 0).toString(16).toUpperCase() : String(exitCode);
      throw new Error("本地排版程序未完成（退出码 " + code + (diagnostic ? "，" + diagnostic : "") + "）。");
    }
    return result;
  } finally {
    processes.delete(proc);
    await proc.kill().catch(() => {});
  }
}

function isSourcePDF(item) {
  return item && !item.deleted && item.isPDFAttachment() && !/-EN-ZH\.pdf$/i.test(item.attachmentFilename || "")
    && !/^双语对照（左英右中） · /.test(item.getField("title") || "");
}

function canTranslate(item) {
  return isSourcePDF(item) || (item?.isRegularItem() && !item.deleted &&
    item.getAttachments().some(id => isSourcePDF(Zotero.Items.get(id))));
}

async function sourceFor(item) {
  if (isSourcePDF(item)) return item;
  if (item?.isRegularItem() && !item.deleted) {
    const best = await item.getBestAttachment();
    if (isSourcePDF(best)) return best;
    return item.getAttachments().map(id => Zotero.Items.get(id)).find(isSourcePDF);
  }
}

async function translateSource(source, settings, progress) {
  if (!isSourcePDF(source) || source.parentItem?.deleted) throw new Error("原 PDF 或论文已移到回收站，或不再可用。");
  const library = Zotero.Libraries.get(source.libraryID);
  if (!library.filesEditable || !library.editable) throw new Error("这个文库没有写入附件的权限。");
  if (activeItems.has(source.id)) throw new Error("这篇论文正在翻译中。");
  activeItems.add(source.id);
  try {
    let path = await source.getFilePathAsync();
    if ((!path || !await IOUtils.exists(path)) && source.isStoredFileAttachment()) {
      try { await Zotero.Sync.Runner.downloadFile(source); } catch {}
      path = await source.getFilePathAsync();
    }
    if (!path || !await IOUtils.exists(path)) throw new Error("原 PDF 不在本机。请先在 Zotero 中打开或定位该附件。");
    const info = await IOUtils.stat(path);
    const receiptName = "result." + source.libraryID + "." + source.key;
    const sourceAndModel = [info.size, info.lastModified, settings.baseURL, settings.model];
    const oldFingerprint = JSON.stringify(sourceAndModel);
    const fingerprint = JSON.stringify([...sourceAndModel, "tables-1"]);
    let saved;
    try { saved = JSON.parse(getPref(receiptName) || "null"); } catch {}
    const receipts = (Array.isArray(saved) ? saved : [saved]).filter(r => typeof r?.fingerprint === "string" && r?.key);
    const receipt = receipts.find(r => r.fingerprint === fingerprint);
    if (receipt) {
      const existing = Zotero.Items.getByLibraryAndKey(source.libraryID, receipt.key);
      if (existing && !existing.deleted && await existing.fileExists()) {
        return { attachment: existing, reused: true, review: [] };
      }
    }
    const prior = receipts.find(r => r.fingerprint === oldFingerprint);
    const oldAttachment = prior && Zotero.Items.getByLibraryAndKey(source.libraryID, prior.key);
    const previousPair = oldAttachment && !oldAttachment.deleted && await oldAttachment.fileExists()
      ? await oldAttachment.getFilePathAsync() : undefined;
    progress({ stage: "正在启动本机排版引擎", percent: 0 });
    return await withJobDirectory(async work => {
      const status = await runEngine(work, { ...settings, action: "translate", input: path, previousPair }, progress);
      if (stopping || source.deleted || source.parentItem?.deleted) throw new Error("任务已停止，或原论文已移到回收站。");
      const finalPath = PathUtils.join(work, "bilingual.pdf");
      if (!await IOUtils.exists(finalPath)) throw new Error("未找到已校验的双语 PDF。");
      const base = source.attachmentFilename.replace(/\.pdf$/i, "").slice(0, 105);
      const attachment = await Zotero.Attachments.importFromFile({
        file: finalPath, fileBaseName: base + "-EN-ZH", contentType: "application/pdf",
        title: "双语对照（左英右中） · " + settings.model + (previousPair ? " · 表格修订版" : "") + " · " + base, libraryID: source.libraryID,
        ...(source.parentID ? { parentItemID: source.parentID } : { collections: source.getCollections() }),
      });
      const current = receipts.filter(r => {
        if (r.fingerprint === fingerprint) return false;
        try {
          const [size, mtime] = JSON.parse(r.fingerprint);
          return size === info.size && mtime === info.lastModified;
        } catch { return false; }
      });
      current.push({ fingerprint, key: attachment.key });
      setPref(receiptName, JSON.stringify(current));
      if (!source.parentID) {
        await Zotero.DB.executeTransaction(async () => {
          attachment.addRelatedItem(source);
          source.addRelatedItem(attachment);
          await attachment.save();
          await source.save();
        });
      }
      return { attachment, reused: false, review: status.review };
    });
  } finally {
    activeItems.delete(source.id);
  }
}

async function translate(item, win) {
  const source = await sourceFor(item);
  if (!source) throw new Error("请选择一篇带有英文 PDF 的论文，或直接选中原始 PDF 附件。");
  const notice = new Zotero.ProgressWindow({ window: win });
  let line;
  try {
    const result = await translateSource(source, await credentials(), event => {
      if (!line) {
        notice.changeHeadline("全文双语 PDF");
        notice.show();
        line = new notice.ItemProgress("attachmentPDF", "");
      }
      line.setText(event.stage + " · " + event.percent + "%");
      line.setProgress(event.percent);
    });
    if (line) {
      line.setProgress(100);
      line.setText(result.review.length ? "双语附件已保存，请核对第 " + result.review.join("、") + " 页的译文。" : "双语 PDF 已保存到文库。");
      notice.startCloseTimer(result.review.length ? 16000 : 5000);
    }
    await win.ZoteroPane.selectItem(result.attachment.id);
    return result.attachment;
  } catch (e) {
    notice.close();
    throw e;
  }
}

async function batchSources(items) {
  const selectedParents = new Set(items.filter(isSourcePDF).map(item => item.parentID));
  const seen = new Set(), rows = [];
  let duplicates = 0;
  for (const item of items) {
    // An explicit selection of one or more child PDFs overrides the parent's default PDF.
    if (item.isRegularItem() && selectedParents.has(item.id)) { duplicates++; continue; }
    const row = { title: item.getField("title") || item.attachmentFilename || "所选条目", state: "waiting", detail: "" };
    try {
      const source = await sourceFor(item);
      if (!source) {
        row.state = "skipped";
        row.detail = "没有可翻译的原始 PDF";
      } else {
        if (seen.has(source.id)) { duplicates++; continue; }
        seen.add(source.id);
        row.sourceID = source.id;
        row.title = source.parentItem?.getField("title") || source.attachmentFilename || row.title;
        row.filename = source.attachmentFilename;
      }
    } catch (err) {
      row.state = "failed";
      row.detail = err.message;
    }
    rows.push(row);
  }
  return { rows, duplicates };
}

const batchLabels = { waiting: "等待中", working: "翻译中", saved: "已保存", reused: "已复用",
  skipped: "已跳过", failed: "失败", unstarted: "未开始" };

function closeBatchView(job) {
  if (job?.view) { job.view.host.remove(); job.view = null; }
}

function batchSummary(job) {
  if (job.preparing) return "正在整理所选 PDF…";
  const counts = { waiting: 0, working: 0, saved: 0, reused: 0, skipped: 0, failed: 0, unstarted: 0 };
  for (const row of job.rows) counts[row.state]++;
  const finished = job.rows.length - counts.waiting - counts.working - counts.unstarted;
  const parts = [job.running ? "已处理 " + finished + " / " + job.rows.length : (job.error || job.stopRequested ? "批量翻译已停止" : "批量翻译完成")];
  for (const state of ["saved", "reused", "skipped", "failed", "unstarted"]) {
    if (counts[state]) parts.push(batchLabels[state] + " " + counts[state]);
  }
  if (job.duplicates) parts.push("已合并重复选择 " + job.duplicates);
  return parts.join("　");
}

function showBatch(job, win) {
  closeBatchView(job);
  const doc = win.document;
  const element = name => doc.createElementNS("http://www.w3.org/1999/xhtml", name);
  const host = element("div");
  const shadow = host.attachShadow({ mode: "open" });
  const style = element("style");
  style.textContent = Zotero.File.getContentsFromURL(rootURI + "batch.css");
  const template = new win.DOMParser().parseFromString(Zotero.File.getContentsFromURL(rootURI + "batch.xhtml"), "application/xhtml+xml");
  shadow.append(style, doc.importNode(template.documentElement, true));
  doc.documentElement.append(host);
  const find = id => shadow.getElementById(id);
  job.view = { host, win, element, rows: [], list: find("papers"), summary: find("summary"),
    provider: find("provider"), stop: find("stop"), close: find("close") };
  find("stop").addEventListener("click", () => {
    job.stopRequested = true;
    renderBatch(job);
  });
  find("close").addEventListener("click", () => closeBatchView(job));
  renderBatch(job);
}

function renderBatch(job, changed, progressOnly = false) {
  const view = job.view;
  if (!view || view.win.closed || !view.host.isConnected) return;
  while (view.rows.length < job.rows.length) {
    const row = job.rows[view.rows.length];
    const li = view.element("li"), title = view.element("span"), status = view.element("small"), open = view.element("button");
    title.className = "paper-title";
    title.textContent = row.title;
    title.title = row.filename || row.title;
    open.textContent = "打开译本";
    open.addEventListener("click", () => Zotero.Reader.open(row.attachmentID).catch(e => {
      Services.prompt.alert(view.win, "全文双语 PDF", e.message);
    }));
    li.append(title, status, open);
    view.list.append(li);
    view.rows.push({ li, status, open });
  }
  function update(row, index) {
    const { li, status, open } = view.rows[index];
    li.dataset.state = row.state;
    status.textContent = batchLabels[row.state] + (row.detail ? " · " + row.detail : "");
    open.hidden = !row.attachmentID;
  }
  if (changed) update(changed, changed.index);
  else job.rows.forEach(update);
  if (progressOnly) return;
  view.summary.textContent = batchSummary(job);
  view.provider.textContent = job.error || job.provider || "";
  view.stop.hidden = !job.running;
  view.stop.disabled = job.stopRequested;
  view.stop.textContent = job.stopRequested ? "正在停止…" : "停止后续任务";
  view.close.textContent = job.running ? "收起" : "关闭";
}

async function runBatch(job, items) {
  try {
    Object.assign(job, await batchSources(items));
    job.rows.forEach((row, index) => { row.index = index; });
    job.preparing = false;
    renderBatch(job);
    if (!job.rows.some(r => r.state === "waiting") || job.stopRequested || stopping) return;
    // Resolve the provider once so switching settings cannot redirect a running batch.
    const settings = await credentials();
    job.provider = providerLabel(settings.baseURL) + " · " + settings.model;
    for (const row of job.rows) {
      if (job.stopRequested || stopping) break;
      if (row.state !== "waiting") continue;
      if (activeItems.has(row.sourceID)) {
        row.state = "skipped";
        row.detail = "该 PDF 已在翻译中";
        renderBatch(job, row);
        continue;
      }
      row.state = "working";
      renderBatch(job, row);
      try {
        const result = await translateSource(Zotero.Items.get(row.sourceID), settings, event => {
          row.detail = event.stage + " · " + event.percent + "%";
          renderBatch(job, row, true);
        });
        row.attachmentID = result.attachment.id;
        row.state = result.reused ? "reused" : "saved";
        row.detail = result.review.length ? "请核对第 " + result.review.join("、") + " 页" : "";
      } catch (err) {
        row.state = "failed";
        row.detail = err.message;
      }
      renderBatch(job, row);
    }
  } catch (err) {
    job.error = err.message;
  } finally {
    for (const row of job.rows) if (row.state === "waiting") row.state = "unstarted";
    job.preparing = false;
    job.running = false;
    renderBatch(job);
  }
}

async function translateBatch(items, win) {
  if (lastBatch?.running) {
    const existing = lastBatch;
    showBatch(existing, win);
    await existing.done;
    return existing.rows;
  }
  closeBatchView(lastBatch);
  const job = { rows: [], duplicates: 0, preparing: true, running: true, stopRequested: false };
  showBatch(job, win);
  lastBatch = job;
  job.done = runBatch(job, Array.from(items));
  await job.done;
  return job.rows;
}

function bindSettings(section) {
  if (section.dataset.bound) return;
  section.dataset.bound = "1";
  const form = section.querySelector("form");
  const { provider, baseURL: address, model, key, test } = form.elements;
  const active = form.querySelector("[data-active]");
  const keyLabel = form.querySelector("[data-key-label]");
  const keyStatus = form.querySelector("[data-key-status]");
  const status = form.querySelector("[role=status]");
  function fillOptions(selected) {
    provider.replaceChildren();
    const choices = Array.from(profileModels().keys(), base => [base, providerLabel(base)]);
    for (const [value, label] of [...choices, ["", "添加自定义 API…"]]) {
      const option = section.ownerDocument.createElementNS("http://www.w3.org/1999/xhtml", "option");
      option.value = value;
      option.textContent = label;
      provider.appendChild(option);
    }
    provider.value = selected;
  }

  function updateActive() {
    const base = getPref("endpoint") || defaultEndpoint;
    active.textContent = "当前翻译服务为 " + providerLabel(base) + "，模型为 " + (getPref("model") || defaultModel) + "。";
  }
  async function updateKeyStatus() {
    const value = address.value;
    try {
      const login = await savedLogin(normalizeEndpoint(value));
      if (value === address.value) keyStatus.textContent = login ? "此地址已保存密钥。留空会继续使用它。" : "此地址尚未保存密钥。";
    } catch { keyStatus.textContent = ""; }
  }
  function loadChoice() {
    const selected = provider.value;
    address.value = selected;
    address.readOnly = Boolean(selected);
    model.value = profileModels().get(selected) || "";
    key.value = "";
    keyLabel.textContent = selected ? providerLabel(selected) + " API 密钥" : "API 密钥";
    keyStatus.textContent = "";
    status.textContent = "";
    if (selected) void updateKeyStatus();
  }
  provider.addEventListener("change", loadChoice);
  address.addEventListener("input", () => { key.value = ""; keyStatus.textContent = ""; });
  address.addEventListener("change", updateKeyStatus);
  async function apply(check) {
    const fields = form.querySelector("fieldset");
    fields.disabled = true;
    try {
      status.textContent = check ? "正在测试连接…" : "正在保存…";
      await saveSettings(address.value, model.value, key.value, check);
      fillOptions(getPref("endpoint"));
      loadChoice();
      key.value = "";
      updateActive();
      const label = providerLabel(getPref("endpoint"));
      status.textContent = check ? label + " 已返回中文译文。设置已保存并启用。" : "已保存并启用 " + label + "。";
    } catch (e) { status.textContent = e.message; }
    finally { fields.disabled = false; }
  }
  form.addEventListener("submit", event => { event.preventDefault(); void apply(false); });
  test.addEventListener("click", () => void apply(true));
  fillOptions(getPref("endpoint") || defaultEndpoint);
  loadChoice();
  updateActive();
}

function addLocale(win) {
  for (const resource of ["bilingual-paper.ftl", "bilingual-paper-batch.ftl"]) {
    win.MozXULElement.insertFTLIfNeeded(resource);
  }
}
function install() {}
function uninstall() {}
async function startup(data) {
  await Zotero.initializationPromise;
  rootURI = data.rootURI;
  stopping = false;
  Zotero.BilingualPaper = { bindSettings, saveSettings, translate, translateBatch };
  await Zotero.PreferencePanes.register({
    pluginID: PLUGIN, id: PANE, label: "全文双语 PDF", src: rootURI + "preferences.xhtml",
    stylesheets: [rootURI + "preferences.css"],
  });
  for (const win of Zotero.getMainWindows()) addLocale(win);
  menuID = Zotero.MenuManager.registerMenu({
    pluginID: PLUGIN, menuID: "bilingual-paper-translate", target: "main/library/item",
    menus: [{ menuType: "menuitem", l10nID: "bilingual-paper-translate",
      onShowing(_event, ctx) { ctx.setVisible(ctx.items?.length === 1 && canTranslate(ctx.items[0])); },
      onCommand(event, ctx) {
        const win = event.target.ownerGlobal;
        translate(ctx.items[0], win).catch(e => {
          if (!stopping) Services.prompt.alert(win, "全文双语 PDF", e.message);
        });
      },
    }, {
      menuType: "menuitem", l10nID: "bilingual-paper-batch",
      onShowing(_event, ctx) {
        ctx.setVisible(ctx.items?.length > 1 && ctx.items.some(canTranslate));
        ctx.setEnabled(!lastBatch?.running);
      },
      onCommand(event, ctx) {
        const win = event.target.ownerGlobal;
        translateBatch(ctx.items, win).catch(e => {
          if (!stopping) Services.prompt.alert(win, "批量翻译", e.message);
        });
      },
    }, {
      menuType: "menuitem", l10nID: "bilingual-paper-batch-status",
      onShowing(_event, ctx) { ctx.setVisible(Boolean(lastBatch)); },
      onCommand(event) { if (lastBatch) showBatch(lastBatch, event.target.ownerGlobal); },
    }],
  });
}
function onMainWindowLoad({ window }) { addLocale(window); }
function shutdown(_data, reason) {
  stopping = true;
  if (lastBatch) { lastBatch.stopRequested = true; closeBatchView(lastBatch); }
  for (const proc of processes) proc.kill().catch(() => {});
  if (reason === APP_SHUTDOWN) return;
  if (menuID) Zotero.MenuManager.unregisterMenu(menuID);
  delete Zotero.BilingualPaper;
}
