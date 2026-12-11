const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function fixture() {
  const items = new Map();
  let nextID = 0;
  function item(kind, name, parent) {
    const value = {
      id: ++nextID, parentID: parent?.id, parentItem: parent, attachmentFilename: kind === 'pdf' ? name : null,
      getField: () => name, isPDFAttachment: () => kind === 'pdf', isRegularItem: () => kind === 'parent',
      getAttachments: () => value.children.map(i => i.id), getBestAttachment: async () => value.children[0], children: [],
    };
    parent?.children.push(value);
    items.set(value.id, value);
    return value;
  }
  const api = vm.createContext({ Zotero: { Items: { get: id => items.get(id) } } });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'bootstrap.js'), 'utf8'), api);
  vm.runInContext('showBatch = () => {}; renderBatch = () => {};', api);
  api.credentials = async () => ({ baseURL: 'https://api.deepseek.com', model: 'fixture-model' });
  return { item, api, evaluate: script => vm.runInContext(script, api) };
}

test('explicit attachments override the parent and previously generated PDFs are skipped', async () => {
  const { item, api } = fixture();
  const parent = item('parent', 'Study');
  item('pdf', 'primary.pdf', parent);
  const supplement = item('pdf', 'supplement.pdf', parent);
  const translated = item('pdf', 'previous-EN-ZH.pdf', parent);
  const renamed = item('pdf', 'renamed.pdf', parent);
  renamed.getField = () => '双语对照（左英右中） · a renamed result';
  const chinese = item('pdf', 'previous-ZH-only.pdf', parent);
  const plan = await api.batchSources([parent, supplement, supplement, translated, renamed, chinese, item('note', 'Note')]);
  assert.equal(plan.duplicates, 2);
  assert.deepEqual(Array.from(plan.rows, r => r.state), ['waiting', 'skipped', 'skipped', 'skipped', 'skipped']);
  assert.equal(plan.rows[0].sourceID, supplement.id);
});

test('a batch runs in order with one provider, continues after failure and reports saved and reused attachments', async () => {
  const { item, api } = fixture();
  const docs = ['first.pdf', 'bad.pdf', 'last.pdf'].map(n => item('pdf', n));
  const seen = [];
  let settingsCalls = 0, active = 0;
  const settings = { baseURL: 'https://api.deepseek.com', model: 'same' };
  api.credentials = async () => { settingsCalls++; return settings; };
  api.translateSource = async (source, config, progress, output) => {
    assert.equal(++active, 1);
    assert.equal(config, settings);
    assert.equal(output, 'both');
    seen.push(source.id);
    try {
      progress({ stage: '排版', percent: 40 });
      await new Promise(resolve => setImmediate(resolve));
      if (source === docs[1]) throw Error('源文件损坏');
      return {
        attachments: [
          { format: 'bilingual', item: { id: source.id + 50 } },
          { format: 'chinese', item: { id: source.id + 100 } },
        ],
        reused: source === docs[0], review: source === docs[2] ? [2] : [],
      };
    } finally { active--; }
  };
  const rows = await api.translateBatch(docs, {}, 'both');
  assert.equal(settingsCalls, 1);
  assert.deepEqual(seen, docs.map(d => d.id));
  assert.deepEqual(Array.from(rows, r => r.state), ['reused', 'failed', 'saved']);
  assert.equal(rows[1].detail, '源文件损坏');
  assert.match(rows[2].detail, /2/);
  assert.equal(rows[2].attachmentID, docs[2].id + 50);
  assert.deepEqual(Array.from(rows[2].attachments, a => a.id), [docs[2].id + 50, docs[2].id + 100]);
});

test('reopening a running batch does not submit twice; stop lets the active document finish', async () => {
  const { item, api, evaluate } = fixture();
  const docs = [item('pdf', 'x.pdf'), item('pdf', 'y.pdf')];
  let release, started;
  const ready = new Promise(resolve => { started = resolve; });
  const gate = new Promise(resolve => { release = resolve; });
  let calls = 0;
  api.translateSource = async source => {
    calls++;
    started();
    await gate;
    return { attachments: [{ format: 'bilingual', item: { id: source.id + 10 } }], reused: false, review: [] };
  };
  const first = api.translateBatch(docs, {});
  await ready;
  const reopened = api.translateBatch(docs, {});
  evaluate('lastBatch.stopRequested = true');
  release();
  const [a, b] = await Promise.all([first, reopened]);
  assert.equal(calls, 1);
  assert.equal(a, b);
  assert.deepEqual(Array.from(a, r => r.state), ['saved', 'unstarted']);
});

test('missing credentials leave every pending item unstarted; empty selections never require credentials', async () => {
  const { item, api, evaluate } = fixture();
  let attempts = 0;
  api.credentials = async () => { attempts++; throw Error('请填写密钥'); };
  const skipped = await api.translateBatch([item('note', 'Note')], {});
  assert.equal(skipped[0].state, 'skipped');
  assert.equal(attempts, 0);
  const rows = await api.translateBatch([item('pdf', 'x.pdf'), item('pdf', 'y.pdf')], {});
  assert.equal(attempts, 1);
  assert.equal(evaluate('lastBatch.error'), '请填写密钥');
  assert.deepEqual(Array.from(rows, r => r.state), ['unstarted', 'unstarted']);
});
