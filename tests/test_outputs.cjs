const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function fixture() {
  const prefs = new Map();
  const stored = new Map();
  const files = new Set(['paper.pdf']);
  const inputs = [];
  const imports = [];
  const settings = { baseURL: 'https://api.deepseek.com', model: 'fixture-model' };
  const fileInfo = { size: 810, lastModified: 420 };
  const source = {
    id: 7, key: 'SOURCE', libraryID: 1, parentID: 2, attachmentFilename: 'paper.pdf',
    getField: () => 'paper.pdf', isPDFAttachment: () => true, getFilePathAsync: async () => 'paper.pdf',
  };
  const prefName = 'extensions.bilingualPaper.result.1.SOURCE';
  const install = (key, filename, title) => {
    const item = {
      id: stored.size + 20, key, attachmentFilename: filename, getField: () => title,
      isPDFAttachment: () => true, getFilePathAsync: async () => filename, fileExists: async () => files.has(filename),
    };
    stored.set(key, item);
    files.add(filename);
    return item;
  };
  const attachments = {
    async importFromFile(info) {
      assert(files.has(info.file));
      assert.equal(info.parentItemID, 2);
      imports.push(info);
      return install('NEW' + imports.length, info.fileBaseName + '.pdf', info.title);
    },
  };
  const api = vm.createContext({
    Zotero: {
      Prefs: { get: name => prefs.get(name), set: (name, value) => prefs.set(name, value) },
      Libraries: { get: () => ({ editable: true, filesEditable: true }) },
      Items: { getByLibraryAndKey: (_libraryID, key) => stored.get(key) },
      Attachments: attachments,
    },
    IOUtils: { stat: async () => fileInfo, exists: async file => files.has(file) },
    PathUtils: { join: path.posix.join },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'bootstrap.js'), 'utf8'), api);
  api.withJobDirectory = async callback => callback('work');
  api.runEngine = async (work, options) => {
    inputs.push(options);
    const reusedFormats = options.outputs.filter(name => options.cached[name]);
    for (const name of options.outputs) {
      if (!reusedFormats.includes(name)) files.add(path.posix.join(work, name + '.pdf'));
    }
    return { review: [], reusedFormats };
  };
  const run = (mode, config = settings) => api.translateSource(source, config, () => {}, mode);
  function seedBilingual(markupChecked) {
    const old = install('OLD', 'paper-EN-ZH.pdf', '双语对照（左英右中） · fixture-model · paper');
    const fingerprint = JSON.stringify([fileInfo.size, fileInfo.lastModified, settings.baseURL, settings.model, 'tables-1']);
    prefs.set(prefName, JSON.stringify({ fingerprint, key: old.key, markupChecked }));
    return old;
  }
  return { api, attachments, files, inputs, imports, run, seedBilingual, settings };
}

test('an existing v1.3.2 bilingual receipt can supply a distinct Chinese PDF without replacing either version', async () => {
  const { api, inputs, imports, run, seedBilingual, settings } = fixture();
  const old = seedBilingual();
  const chinese = await run('chinese');
  assert.deepEqual(Array.from(inputs[0].outputs), ['chinese']);
  assert.equal(inputs[0].cached.bilingual, old.attachmentFilename);
  assert.equal(imports[0].fileBaseName, 'paper-ZH-only');
  assert.match(imports[0].title, /^中文版 · /);
  assert.equal(api.isSourcePDF(chinese.attachments[0].item), false);
  assert.equal(api.isSourcePDF(old), false);
  const both = await run('both');
  assert.equal(both.reused, true);
  assert.equal(both.attachments[0].item, old);
  assert.equal(both.attachments[1].item, chinese.attachments[0].item);
  assert.deepEqual(Array.from(inputs[1].outputs), ['bilingual']);
  await run('both');
  assert.equal(inputs.length, 2);
  await run('chinese', { ...settings, model: 'other-model' });
  assert.deepEqual(Object.keys(inputs[2].cached), []);
});

test('a legacy attachment with leaked markers is replaced in the reuse receipt by a separate revision', async () => {
  const { api, files, imports, run, seedBilingual } = fixture();
  const old = seedBilingual();
  api.runEngine = async () => ({ review: [] });
  // The staged path is supplied only if the engine writes a repaired PDF.
  await assert.rejects(run('bilingual'), /未找到已校验/);
  assert.equal(imports.length, 0);
  assert.equal(await old.fileExists(), true);
  api.runEngine = async (work, job) => {
    assert.equal(job.cached.bilingual, old.attachmentFilename);
    files.add(path.posix.join(work, 'bilingual.pdf'));
    return { review: [] };
  };
  const revision = await run('bilingual');
  assert.equal(revision.reused, false);
  assert.notEqual(revision.attachments[0].item.id, old.id);
  assert.match(imports[0].title, /排版修订版/);
  assert.equal((await run('bilingual')).attachments[0].item, revision.attachments[0].item);
  assert.equal(imports.length, 1);
});

test('a PDF checked before the reference repair is checked once more before reuse', async () => {
  const { inputs, imports, run, seedBilingual } = fixture();
  const old = seedBilingual(1);
  const first = await run('bilingual');
  assert.equal(first.attachments[0].item, old);
  assert.equal(inputs.length, 1);
  assert.equal(imports.length, 0);
  await run('bilingual');
  assert.equal(inputs.length, 1);
});

test('the combined output translates once and can retry an interrupted save from the first attachment', async () => {
  const { attachments, inputs, imports, run } = fixture();
  const importFile = attachments.importFromFile;
  attachments.importFromFile = async info => {
    if (info.fileBaseName.endsWith('-ZH-only')) throw Error('示例保存错误');
    return importFile(info);
  };
  await assert.rejects(run('both'), /示例保存错误/);
  assert.deepEqual(Array.from(inputs[0].outputs), ['bilingual', 'chinese']);
  assert.deepEqual(Object.keys(inputs[0].cached), []);
  assert.equal(imports.length, 1);

  attachments.importFromFile = importFile;
  const retried = await run('both');
  assert.deepEqual(Array.from(inputs[1].outputs), ['chinese']);
  assert.equal(inputs[1].cached.bilingual, 'paper-EN-ZH.pdf');
  assert.deepEqual(Array.from(retried.attachments, ({ format }) => format), ['bilingual', 'chinese']);
  assert.equal(imports.length, 2);
  assert.equal((await run('both')).reused, true);
  assert.equal(inputs.length, 2);
});
