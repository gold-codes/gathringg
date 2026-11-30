const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function shared() {
  const context = vm.createContext({});
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../gathringg/static/visitor-shared.js'), 'utf8'), context);
  return vm.runInContext('VisitorShared', context);
}

test('shared visitor rendering escapes field and ticket data', () => {
  const visitor = shared();
  const form = visitor.registration([{id: 'x"', label: '<Name>', type: 'dropdown', required: true, options: ['<bad>']}], 'visitor');
  assert.match(form, /&lt;Name&gt;/);
  assert.match(form, /name="x&amp;quot;"|name="x&quot;"/);
  assert.match(form, /&lt;bad&gt;/);
  const ticket = visitor.ticket('<token>', {status: '<waiting>', position: '<1>'}, 'visitor');
  assert.match(ticket, /&lt;token&gt;/);
  assert.match(ticket, /&lt;waiting&gt;/);
  assert.match(ticket, /&lt;1&gt;/);
  assert.match(ticket, /%3Ctoken%3E\/qr/);
});

test('both visitor shells render escaped descriptions and long text controls', () => {
  const visitor = shared();
  for (const shell of ['host', 'visitor']) {
    const html = visitor.registration([{id:'notes', label:'Notes', type:'textarea', required:true, description:'<help>'}], shell);
    assert.match(html, /<textarea\b[^>]*name="notes"[^>]*required/);
    assert.match(html, /&lt;help&gt;/);
    assert.doesNotMatch(html, /<help>/);
  }
});

test('shared registration collects checkbox false and omits empty optional fields', () => {
  const visitor = shared();
  const values = new Map([['name', 'Sam'], ['empty', '']]);
  const data = {has: key => values.has(key), get: key => values.get(key)};
  const answers = visitor.answers([{id:'name',type:'text'}, {id:'empty',type:'text'}, {id:'check',type:'checkbox'}], data);
  assert.deepEqual(JSON.parse(JSON.stringify(answers)), {name:'Sam',check:false});
});

test('both shells allow decimal number input', () => {
  for (const shell of ['host', 'visitor']) {
    const html = shared().registration([{id:'amount', label:'Amount', type:'number'}], shell);
    assert.match(html, /<input\b[^>]*type="number"[^>]*step="any"/);
  }
});

test('legacy sessions without an identity retain the legacy answers payload', () => {
  const data = {has: () => true, get: () => '1.25'};
  const result = shared().registrationAnswers({fields:[{id:'n',type:'number'}]}, data);
  assert.deepEqual(JSON.parse(JSON.stringify(result)), {n:'1.25'});
});

for (const [script, card] of [['visitor.js', '#card'], ['app.js', '#visitorCard']]) {
  test(`${script} explains a session conflict without clearing entered answers`, async () => {
    const elements = {};
    const element = id => elements[id] ||= {hidden: id === '#host' || id === '#logout', textContent:'', innerHTML:''};
    const form = {value: 'Sam'};
    const location = {search: ''};
    const context = vm.createContext({
      document: {querySelector:element, querySelectorAll:()=>[], hidden:false}, location,
      history: {replaceState: () => { throw Error('unexpected navigation'); }},
      FormData: class { constructor(target) { this.target = target; } has() { return true; } get() { return this.target.value; } },
      URLSearchParams, setInterval:()=>{}, console,
      fetch: async url => url === '/api/session'
        ? {ok:true, json:async () => ({id:'old', name:'Old', created:123, accepting:true, fields:[{id:'name',label:'Name',type:'text'}]})}
        : {ok:false, status:409, json:async () => ({detail:'Session changed'})},
    });
    for (const file of ['visitor-shared.js', script]) vm.runInContext(fs.readFileSync(path.join(__dirname, '../gathringg/static', file), 'utf8'), context);
    await new Promise(resolve => setImmediate(resolve));
    const html = element(card).innerHTML;
    await element('#register').onsubmit({preventDefault(){}, target:form});
    assert.match(element('#notice').textContent, /session.*changed/i);
    assert.match(element('#notice').textContent, /refresh.*current form/i);
    assert.match(element('#notice').textContent, /answers.*(lost|cleared)/i);
    assert.equal(form.value, 'Sam');
    assert.equal(element(card).innerHTML, html);
    assert.equal(location.search, '');
  });
  for (const detail of ['Registration is closed', 'Capacity reached']) {
    test(`${script} shows the server's ${detail} conflict without clearing answers`, async () => {
      const elements = {};
      const element = id => elements[id] ||= {hidden: id === '#host' || id === '#logout', textContent:'', innerHTML:''};
      const form = {value:'Sam'};
      const location = {search:''};
      const context = vm.createContext({
        document:{querySelector:element, querySelectorAll:()=>[], hidden:false}, location,
        history:{replaceState:()=>{ throw Error('unexpected navigation'); }},
        FormData:class { constructor(target) { this.target = target; } has() { return true; } get() { return this.target.value; } },
        URLSearchParams, setInterval:()=>{}, console,
        fetch:async url => url === '/api/session'
          ? {ok:true, json:async () => ({id:'old', name:'Old', created:123, accepting:true, fields:[{id:'name',label:'Name',type:'text'}]})}
          : {ok:false, status:409, json:async () => ({detail})},
      });
      for (const file of ['visitor-shared.js', script]) vm.runInContext(fs.readFileSync(path.join(__dirname, '../gathringg/static', file), 'utf8'), context);
      await new Promise(resolve => setImmediate(resolve));
      const html = element(card).innerHTML;
      await element('#register').onsubmit({preventDefault(){}, target:form});
      assert.equal(element('#notice').textContent, detail);
      assert.equal(form.value, 'Sam');
      assert.equal(element(card).innerHTML, html);
      assert.equal(location.search, '');
    });
  }
  test(`${script} registers and refreshes the issued ticket through the shared component`, async () => {
    const elements = {};
    const element = id => elements[id] ||= {hidden: id === '#host' || id === '#logout', textContent:'', innerHTML:''};
    const calls = [];
    const location = {search: ''};
    const session = {id:'session-1', created:123, name:'Example', accepting:true, fields:[{id:'name',label:'Name',type:'text',required:true},{id:'consent',label:'Consent',type:'checkbox',required:false}]};
    const context = vm.createContext({
      document: {querySelector:element, querySelectorAll:()=>[], hidden:false}, location,
      history: {replaceState: (_a, _b, url) => { location.search = url.slice(url.indexOf('?')); }},
      FormData: class { has(k) { return k === 'name'; } get() { return 'Sam'; } },
      URLSearchParams, setInterval:()=>{}, console,
      fetch: async (url, options = {}) => {
        calls.push({url, options});
        return {ok:true, json:async () => url === '/api/session' ? session : url === '/api/register' ? {ticket:'sample-ticket'} : {status:'waiting',position:2}};
      },
    });
    for (const file of ['visitor-shared.js', script]) vm.runInContext(fs.readFileSync(path.join(__dirname, '../gathringg/static', file), 'utf8'), context);
    await new Promise(resolve => setImmediate(resolve));
    assert.match(element(card).innerHTML, /Registration/);
    if (script === 'app.js') vm.runInContext("session = {id:'different', name:'Other', created:456, fields:[]}", context);
    await element('#register').onsubmit({preventDefault(){}, target:{}});
    const request = calls.find(c => c.url === '/api/register');
    assert.deepEqual(JSON.parse(request.options.body), {answers:{name:'Sam', consent:false, __gathringg_session_precondition__:{name:'Example',created:123,id:'session-1'}}});
    assert.equal(location.search, '?ticket=sample-ticket');
    assert.match(element(card).innerHTML, /Position 2/);
    await element('#refresh').onclick();
    assert.equal(calls.filter(c => c.url === '/api/ticket/sample-ticket').length, 2);
    assert.ok(!calls.some(c => /\/api\/host|\/api\/registrations/.test(c.url)));
  });
}
