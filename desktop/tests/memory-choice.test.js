// The memory limit the Windows app offers, by the PC's RAM. Run: npm test
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');

const windows = require('../platform/windows');

function pc(t, totalGB, wslconfig) {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'gv-memory-'));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  if (wslconfig) fs.writeFileSync(path.join(home, '.wslconfig'), wslconfig);
  return { home, app: windows.create({ localAppData: home, userProfile: home, totalMemBytes: totalGB * 2 ** 30 }) };
}

test('a 16 GB PC is offered 11 GB, says what Windows keeps, and is ticked', (t) => {
  for (const total of [15.4, 15.7, 16]) {
    const mem = pc(t, total).app.getMemory();
    assert.equal(mem.recommendedGB, 11);
    assert.equal(mem.offered, true);
    assert.equal(mem.defaultOn, true);
    assert.equal(mem.small, true);
    assert.match(mem.label, /up to 11 GB.*Windows keeps about [45] GB/);
  }
});

test('a PC with less than that is offered nothing', (t) => {
  assert.equal(pc(t, 11.8).app.getMemory().offered, false);
  assert.equal(pc(t, 7.8).app.getMemory().offered, false);
});

test('bigger PCs are offered what they were, ticked', (t) => {
  for (const [total, gb] of [[17.5, 9], [23.8, 15], [31.7, 23], [32, 24], [63.7, 55]]) {
    const mem = pc(t, total).app.getMemory();
    assert.deepEqual([mem.recommendedGB, mem.offered, mem.defaultOn], [gb, true, true]);
    assert.equal(mem.small, false);
    assert.equal(mem.label, `Let Guaardvark use up to ${gb} GB of memory`);
  }
});

test('taking it writes one line, asks for a restart of WSL, and going back removes it', (t) => {
  const { home, app } = pc(t, 15.7);
  const file = path.join(home, '.wslconfig');
  assert.equal(app.setMemory(true).needsWslRestart, true);
  assert.match(fs.readFileSync(file, 'utf8'), /\[wsl2\]\r\nmemory=11GB/);
  assert.equal(app.getMemory().on, true);
  assert.equal(app.setMemory(false).needsWslRestart, true);
  assert.equal(fs.existsSync(file), false);
});

test('a memory= the person set is left alone', (t) => {
  const { home, app } = pc(t, 15.7, '[wsl2]\r\nmemory=6GB\r\n');
  const mem = app.getMemory();
  assert.equal(mem.offered, false);
  assert.equal(mem.userValue, '6GB');
  assert.equal(app.setMemory(true).changed, false);
  assert.match(fs.readFileSync(path.join(home, '.wslconfig'), 'utf8'), /memory=6GB/);
});

test('Guaardvark is told what the menu offers, and nothing where there is no menu item', (t) => {
  assert.equal(pc(t, 15.7).app.menuMemoryGB(), '11');
  assert.equal(pc(t, 31.7).app.menuMemoryGB(), '23');
  assert.equal(pc(t, 11.8).app.menuMemoryGB(), '');
  assert.equal(pc(t, 15.7, '[wsl2]\r\nmemory=6GB\r\n').app.menuMemoryGB(), '');
});
