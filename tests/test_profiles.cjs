const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const openai = 'https://api.openai.com/v1';
const deepseek = 'https://api.deepseek.com';
const legacy = 'https://example.invalid/v1';

function plugin() {
  const prefix = 'extensions.bilingualPaper.';
  const prefs = new Map([[prefix + 'endpoint', legacy], [prefix + 'model', 'legacy-model']]);
  const vault = new Map([[legacy, { httpRealm: legacy, password: 'fixture-legacy' }]]);
  const requests = [];
  const context = vm.createContext({
    Zotero: {
      getMainWindow: () => ({ URL }),
      Prefs: { get: name => prefs.get(name), set: (name, value) => prefs.set(name, value) },
    },
    Services: { logins: {
      searchLoginsAsync: async ({ httpRealm }) => vault.has(httpRealm) ? [vault.get(httpRealm)] : [],
      addLoginAsync: async login => vault.set(login.httpRealm, login),
      modifyLogin: async (_, login) => vault.set(login.httpRealm, login),
    } },
    Cc: { '@mozilla.org/login-manager/loginInfo;1': { createInstance: () => ({
      init(_origin, _action, httpRealm, _name, password) { Object.assign(this, { httpRealm, password }); },
    }) } },
    Ci: { nsILoginInfo: {} },
    testRequest: async (_work, settings) => {
      requests.push(settings);
      if (settings.key === 'fixture-rejected') throw new Error('denied');
    },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'bootstrap.js'), 'utf8'), context);
  vm.runInContext('withJobDirectory = callback => callback("job"); runEngine = testRequest;', context);
  return { api: context, prefs, requests };
}

test('each provider retains its own key and model across switches, including existing installations', async () => {
  const { api, prefs, requests } = plugin();
  assert.equal((await api.credentials()).key, 'fixture-legacy');
  await assert.rejects(api.saveSettings(deepseek, 'flash', '', true), /DeepSeek/);
  assert.equal(requests.length, 0);
  await api.saveSettings(deepseek + '/', 'flash', 'fixture-deepseek', true);
  await api.saveSettings(openai, 'mini', 'fixture-openai');
  await api.saveSettings(deepseek, 'flash', '', true);
  assert.equal(requests.at(-1).key, 'fixture-deepseek');
  assert.equal(requests.at(-1).baseURL, deepseek);
  assert.equal(requests.at(-1).action, 'test');
  assert.deepEqual(Object.fromEntries(api.profileModels()), {
    [openai]: 'mini', [deepseek]: 'flash', [legacy]: 'legacy-model',
  });
  assert.equal([...prefs.values()].some(value => value.includes('fixture-')), false);
});

test('failed connection preserves the active profile and the previously saved credential', async () => {
  const { api } = plugin();
  await api.saveSettings(deepseek, 'flash', 'fixture-good', true);
  await api.saveSettings(legacy, 'legacy-model', '');
  await assert.rejects(api.saveSettings(deepseek, 'another-model', 'fixture-rejected', true), /denied/);
  assert.equal((await api.credentials()).baseURL, legacy);
  assert.equal(api.profileModels().get(deepseek), 'flash');
  await api.saveSettings(deepseek, 'flash', '', true);
  assert.equal((await api.credentials()).key, 'fixture-good');
});
