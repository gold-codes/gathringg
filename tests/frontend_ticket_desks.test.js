const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const context = vm.createContext({});
vm.runInContext(fs.readFileSync(path.join(__dirname, '../gathringg/static/visitor-shared.js'), 'utf8'), context);
const shared = vm.runInContext('VisitorShared', context);

test('both shells render assigned desk and instructions appropriate to each status', () => {
  for (const shell of ['host', 'visitor']) {
    const render = status => shared.ticket('ticket', {status, position: 3, desk_name: 'Blue desk'}, shell);
    assert.match(render('waiting'), /Blue desk/);
    assert.match(render('waiting'), /wait/i);
    assert.match(render('waiting'), /Position 3/);
    assert.match(render('called'), /proceed.*Blue desk|Blue desk.*proceed/i);
    assert.match(render('in_service'), /service.*progress|being served/i);
    assert.match(render('completed'), /completed|complete/i);
  }
});

test('next render after transfer replaces the old desk and call instruction', () => {
  for (const shell of ['host', 'visitor']) {
    const before = shared.ticket('t', {status:'called', position:2, desk_name:'Old desk'}, shell);
    const after = shared.ticket('t', {status:'waiting', position:2, desk_name:'New desk'}, shell);
    assert.match(before, /proceed to Old desk/i);
    assert.match(after, /New desk/);
    assert.match(after, /wait/i);
    assert.match(after, /Position 2/);
    assert.doesNotMatch(after, /Old desk|proceed/i);
  }
});

test('escapes data and preserves QR encoding and legacy fallback', () => {
  for (const shell of ['host', 'visitor']) {
    const html = shared.ticket('<t>', {status:'called', desk_name:'<Desk & "A">'}, shell);
    assert.match(html, /&lt;Desk &amp; &quot;A&quot;&gt;/);
    assert.doesNotMatch(html, /<Desk/);
    assert.match(html, /&lt;t&gt;/);
    assert.match(html, /\/api\/ticket\/%3Ct%3E\/qr/);
    const fallback = shared.ticket('t', {status:'called'}, shell);
    assert.match(fallback, /proceed as directed by staff/i);
    assert.doesNotMatch(fallback, /Desk:|undefined|null/);
    const unknown = shared.ticket('t', {status:'<unknown>'}, shell);
    assert.match(unknown, /&lt;unknown&gt;/);
    assert.doesNotMatch(unknown, /<unknown>/);
  }
});
