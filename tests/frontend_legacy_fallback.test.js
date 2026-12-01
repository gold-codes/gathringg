const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const flush = () => new Promise(r => setImmediate(r));
function harness(script, search, fetch) {
  const elements = {};
  const element = id => elements[id] ||= {hidden:id === '#host' || id === '#logout', innerHTML:'', textContent:'', contains:()=>false};
  const location = {search, origin:'http://example.test'};
  const apiFetch = (url, options) => url === '/api/host/visitor-config' ? Promise.resolve({ok:true,json:async()=>({origin:'http://127.0.0.1:45678'})}) : fetch(url, options);
  const context=vm.createContext({document:{querySelector:element,querySelectorAll:()=>[],hidden:false},location,URL,URLSearchParams,fetch:apiFetch,history:{replaceState(){}},FormData:class {has(){return true} get(){return 'Sam'}},setInterval(){},console});
  for (const file of ['visitor-shared.js',script]) vm.runInContext(fs.readFileSync(path.join(__dirname,'../gathringg/static',file),'utf8'),context);
  return {element,run:s=>vm.runInContext(s,context)};
}
const legacy={name:'Legacy event',accepting:true,expires:2000000000,fields:[{id:'name',label:'Name',type:'text'}]};
test('unmigrated host shows legacy queue and uses legacy controls', async()=>{
 const calls=[];
 const h=harness('app.js','',async (url,options={})=>{calls.push({url,options}); return url==='/api/sessions'?{ok:false,status:503,json:async()=>({detail:'Offline migration required'})}:{ok:true,json:async()=>url==='/api/session'?legacy:url==='/api/registrations'?[]:null}});
 await flush(); h.run("token='host'"); await h.run('host()');
 assert.match(h.element('#hostContent').innerHTML,/Legacy event/);
 assert.match(h.element('#hostContent').innerHTML,/migration/i);
 assert.ok(calls.some(c=>c.url==='/api/registrations'));
 await h.element('#toggle').onclick();
 assert.ok(calls.some(c=>c.url==='/api/session/accepting'));
 assert.doesNotMatch(h.element('#hostContent').innerHTML,/session=undefined/);
});

test('host keeps legacy visible when new sessions also exist', async()=>{
 const h=harness('app.js','',async url=>({ok:true,json:async()=>url==='/api/session'?legacy:url==='/api/sessions'?[{id:'new',name:'New event',accepting:true,expires:2000000000}]:[]}));
 await flush(); h.run("token='host'"); await h.run('host()');
 assert.match(h.element('#hostContent').innerHTML,/Legacy event/);
 assert.match(h.element('#hostContent').innerHTML,/New event/);
});
test('unrelated session errors do not trigger legacy writes', async()=>{
 const calls=[]; const h=harness('app.js','',async url=>{calls.push(url); return url==='/api/sessions'?{ok:false,status:503,json:async()=>({detail:'Temporary outage'})}:{ok:true,json:async()=>legacy}});
 await flush(); h.run("token='host'"); await assert.rejects(h.run('host()'),/Temporary outage/);
 assert.equal(calls.filter(x=>x==='/api/session').length,1); // initial visitor only
});
for(const script of ['app.js','visitor.js']) test(`${script} legacy visitor submits to legacy endpoint`,async()=>{
 const calls=[]; const h=harness(script,'',async url=>{calls.push(url);return {ok:true,json:async()=>url==='/api/session'?legacy:url==='/api/register'?{ticket:'t'}:{status:'waiting'}}});
 await flush(); await h.element('#register').onsubmit({preventDefault(){},target:{}});
 assert.ok(calls.includes('/api/register'));
 assert.ok(!calls.some(x=>x.startsWith('/api/sessions/')));
});

for(const script of ['app.js','visitor.js']) test(`${script} never routes an empty scoped link to the legacy session`,async()=>{
 const calls=[]; const h=harness(script,'?session=',async url=>{calls.push(url);return {ok:true,json:async()=>legacy}});
 await flush(); assert.ok(!calls.includes('/api/session')); assert.match(h.element(script==='app.js'?'#notice':'#card').textContent,/invalid.*session/i);
});
