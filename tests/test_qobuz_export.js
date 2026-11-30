const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync(require('node:path').join(__dirname, '../static/qobuz-session-export.js'), 'utf8');

function browser(origin, value) {
  const state = {alerts: [], downloads: [], reads: []};
  const context = vm.createContext({
    location: {origin}, Blob,
    localStorage: {getItem: key => { state.reads.push(key); return value; }},
    alert: text => state.alerts.push(text),
    URL: {createObjectURL: blob => { state.blob = blob; return 'blob:fixture'; }, revokeObjectURL() {}},
    setTimeout() {},
    document: {
      querySelectorAll: () => [], body: {append() {}},
      createElement: () => ({click() { state.downloads.push(this.download); }, remove() {}})
    }
  });
  vm.runInContext(source, context);
  vm.runInContext('exportQobuzAudioSession()', context);
  return state;
}

(async () => {
  const token = 'fixture_token_not_a_real_account_123456';
  const result = browser('https://play.qobuz.com', JSON.stringify({token, email: 'private@example.test', id: 123}));
  assert.deepEqual(result.reads, ['localuser']);
  assert.deepEqual(result.downloads, ['qobuz-audio.cookies.txt']);
  const text = await result.blob.text();
  assert.ok(text.includes('play.qobuz.com\tFALSE\t/\tTRUE\t0\tuser_auth_token\t' + token));
  assert.ok(!text.includes('private@example.test'));
  assert.ok(!text.includes('"id"'));
  assert.equal(result.alerts.length, 0);
  for (const value of [null, '{}', 'invalid json', JSON.stringify({token: 123}), JSON.stringify({token: 'bad\ntoken'})]) {
    const invalid = browser('https://play.qobuz.com', value);
    assert.equal(invalid.downloads.length, 0);
    assert.equal(invalid.alerts.length, 1);
  }
  for (const origin of ['http://play.qobuz.com', 'https://qobuz.com.example.test', 'http://localhost:8511']) {
    const wrong = browser(origin, JSON.stringify({token}));
    assert.equal(wrong.reads.length, 0);
    assert.equal(wrong.downloads.length, 0);
  }
  console.log('Qobuz exporter: origin, session-only export and missing-session cases passed.');
})().catch(error => { console.error(error); process.exitCode = 1; });
