const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const flush = () => new Promise(resolve => setImmediate(resolve));
function harness(script, search, fetch) {
  const elements = {};
  const element = id => elements[id] ||= {hidden:id === '#host' || id === '#logout', innerHTML:'', textContent:'', contains:()=>false};
  const location = {search, origin:'http://example.test'};
  const apiFetch = (url, options) => url === '/api/host/visitor-config' ? Promise.resolve({ok:true,json:async()=>({origin:'http://127.0.0.1:45678'})}) : fetch(url, options);
  const context = vm.createContext({document:{querySelector:element,querySelectorAll:()=>[],hidden:false}, location, URL, URLSearchParams, fetch:apiFetch,
    history:{replaceState:(_a,_b,url)=>{location.search=url.slice(url.indexOf('?'));}},
    FormData:class {has(){return true} get(){return 'Sam'}}, setInterval:()=>{}, console});
  for (const file of ['visitor-shared.js',script]) vm.runInContext(fs.readFileSync(path.join(__dirname,'../gathringg/static',file),'utf8'),context);
  return {element,location,context,run:code=>vm.runInContext(code,context)};
}
test('host uses configured visitor listener port for session links', async()=>{
  const h=harness('app.js','',async url=>({ok:true,json:async()=>url==='/api/host/visitor-config'?{origin:'http://127.0.0.1:45678'}:url==='/api/sessions'?[{id:'a',name:'Alpha',accepting:true,expires:2000000000}]:url.endsWith('/registrations')?[]:null}));
  await flush(); h.run("token='host'"); await h.run('host()');
  assert.match(h.element('#hostContent').innerHTML,/http:\/\/127\.0\.0\.1:45678\/\?session=a/);
});

test('host selects independent sessions and loads their queues', async()=>{
  const calls=[];
  const sessions=[{id:'a',name:'Alpha',accepting:true,expires:2000000000},{id:'b',name:'Beta',accepting:false,expires:2000000000}];
  const h=harness('app.js','',async (url,options={})=>{
    calls.push(url);
    return {ok:true,json:async()=>url==='/api/sessions'?sessions:url.endsWith('/registrations')?[]:null};
  });
  await flush();
  h.run("token='host'; document.querySelector('#host').hidden=false");
  await h.run('host()');
  assert.match(h.element('#hostContent').innerHTML,/Alpha/);
  assert.match(h.element('#hostContent').innerHTML,/Beta/);
  assert.ok(calls.includes('/api/sessions/a/registrations'));
  h.element('#sessionSelect').value='b';
  await h.element('#sessionSelect').onchange();
  assert.ok(calls.includes('/api/sessions/b/registrations'));
  assert.match(h.element('#hostContent').innerHTML,/session=b/);
});

for (const script of ['visitor.js','app.js']) test(`${script} registers against the session in its link`, async()=>{
  const calls=[];
  const h=harness(script,'?session=alpha%2Fone',async (url,options={})=>{
    calls.push({url,options});
    return {ok:true,json:async()=>url.endsWith('/register')?{ticket:'ticket-1'}:url.startsWith('/api/ticket/')?{status:'waiting'}:{id:'alpha/one',name:'Alpha',created:1,accepting:true,fields:[{id:'name',label:'Name',type:'text'}]}};
  });
  await flush();
  assert.equal(calls[0].url,'/api/sessions/alpha%2Fone');
  await h.element('#register').onsubmit({preventDefault(){},target:{}});
  assert.ok(calls.some(c=>c.url==='/api/sessions/alpha%2Fone/register'));
  assert.equal(h.location.search,'?ticket=ticket-1');
});

for (const script of ['visitor.js','app.js']) test(`${script} opens a ticket without loading a session`, async()=>{
  const calls=[];
  harness(script,'?ticket=existing',async url=>{calls.push(url);return {ok:true,json:async()=>({status:'waiting'})}});
  await flush();
  assert.deepEqual(calls,['/api/ticket/existing']);
});

test('status and pause target selected session', async()=>{
  const calls=[]; const row={dataset:{ticket:'t'},value:'waiting'};
  const h=harness('app.js','',async (url,options={})=>{
    calls.push({url,options});
    return {ok:true,json:async()=>url==='/api/sessions'?[{id:'b',name:'Beta',accepting:true,expires:2000000000}]:url.endsWith('/registrations')?[]:null};
  });
  await flush(); h.context.document.querySelectorAll=selector=>selector==='[data-ticket]'?[row]:[];
  h.run("token='host'"); await h.run('host()');
  row.value='called'; await row.onchange();
  assert.ok(calls.some(c=>c.url==='/api/sessions/b/registrations/t/status'));
  await h.element('#toggle').onclick();
  assert.ok(calls.some(c=>c.url==='/api/sessions/b/accepting'));
});
