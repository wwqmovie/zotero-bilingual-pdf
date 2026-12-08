const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function engine({ stdout, stderr = [], exitCode = 0, closeInputEarly = false }) {
  const eofCode = 1;
  function eof() { return Object.assign(new Error('File closed'), { errorCode: eofCode }); }
  function output(chunks) {
    return { async readString() { if (chunks.length) return chunks.shift(); throw eof(); } };
  }
  const proc = {
    stdout: output(stdout), stderr: output(stderr),
    stdin: {
      async write(data) { assert.equal(JSON.parse(data).work, 'test-directory'); },
      async close() { if (closeInputEarly) throw eof(); },
    },
    wait: async () => ({ exitCode }), kill: async () => {},
  };
  const Subprocess = {
    ERROR_END_OF_FILE: eofCode,
    async call(options) { assert.equal(options.stderr, 'pipe'); return proc; },
  };
  const api = vm.createContext({
    Zotero: { File: { getContentsFromURL: () => 'fixture' } },
    Services: { env: { get: () => 'temp' } }, PathUtils: { join: path.join },
    IOUtils: { exists: async () => true, writeUTF8: async () => {} },
    ChromeUtils: { importESModule: () => ({ Subprocess }) },
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '..', 'bootstrap.js'), 'utf8'), api);
  return api.runEngine('test-directory', { action: 'test' });
}

test('a pipe closed at process exit still delivers the complete reply', async () => {
  const result = await engine({ stdout: ['{"type":"res', 'ult","ok":true}'], closeInputEarly: true });
  assert.equal(result.ok, true);
});

test('a worker API error takes precedence over EOF', async () => {
  await assert.rejects(engine({ stdout: ['{"type":"error","message":"API 余额不足。"}\n'],
    closeInputEarly: true, exitCode: 1 }), /API 余额不足/);
});

test('startup failures include the exit code without copying the stderr payload', async () => {
  await assert.rejects(engine({ stdout: [], stderr: ['ImportError: fixture-private-value\n'],
    closeInputEarly: true, exitCode: 1 }), e => /退出码 1，无法加载引擎组件/.test(e.message)
      && !e.message.includes('fixture-private-value'));
});
