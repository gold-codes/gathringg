const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
function harness(deskResponse) {
  const elements = {};
  const element = id => elements[id] ||= {hidden:false, innerHTML:'', textContent:'', contains:()=>false, focus(){}};
  const calls = [];
  const context = vm.createContext({document:{querySelector:element, querySelectorAll:()=>[], hidden:false}, FormData:class {constructor(form){this.form=form} get(name){return this.form.values[name]}}, location:{search:''}, URL, URLSearchParams, setInterval(){}, console,
    fetch:async (url,options={})=>{calls.push({url,options}); let data=url==='/api/sessions'?[{id:'a',name:'Alpha',accepting:true,expires:2000000000}]:url.endsWith('/registrations')?[{ticket:'ticket',answers:{name:'Sam'},status:'waiting',desk_id:'d',priority:2}]:url.endsWith('/desks')?deskResponse.data:url==='/api/host/visitor-config'?{origin:'http://127.0.0.1:45678'}:null; return {ok:!(url.endsWith('/desks')&&deskResponse.status),status:deskResponse.status,json:async()=>data};}});
  for (const file of ['visitor-shared.js','app.js']) vm.runInContext(fs.readFileSync(path.join(__dirname,'../gathringg/static',file),'utf8'),context);
  return {element,calls,context,run:code=>vm.runInContext(code,context)};
}
test('session dashboard renders desks and assignment with escaped data',async()=>{
  const h=harness({data:[{id:'d',name:'<Desk>',enabled:true,waiting:1}]}); h.run("token='host'"); await h.run('host()');
  const html=h.element('#hostContent').innerHTML;
  assert.match(html,/&lt;Desk&gt;/); assert.match(html,/Call next/); assert.match(html,/Priority/); assert.match(html,/in_service/);
  assert.ok(h.calls.some(c=>c.url==='/api/sessions/a/desks' && c.options.headers['X-Host-Token']==='host'));
});
test('desk controls send scoped authenticated mutations',async()=>{
  const h=harness({data:[{id:'d',name:'Desk',enabled:true}]});
  const rename={dataset:{deskRename:'d'},values:{name:'New'}}, toggle={dataset:{deskToggle:'d'}}, next={dataset:{deskNext:'d'}}, assignment={dataset:{assignment:'ticket'},values:{desk_id:'d',priority:'3'}};
  const selectors={'[data-desk-rename]':[rename],'[data-desk-toggle]':[toggle],'[data-desk-next]':[next],'[data-assignment]':[assignment]};
  h.context.document.querySelectorAll=s=>selectors[s]||[];
  h.run("token='host'"); await h.run('host()');
  const event={preventDefault(){}};
  await rename.onsubmit(event); await toggle.onclick(); await next.onclick(); await assignment.onsubmit(event);
  for (const [url,method,body] of [['/api/sessions/a/desks/d','PATCH',{name:'New'}],['/api/sessions/a/desks/d','PATCH',{enabled:false}],['/api/sessions/a/desks/d/call-next','POST',undefined],['/api/sessions/a/registrations/ticket/assignment','POST',{desk_id:'d',priority:3}]]) {
    const call=h.calls.find(c=>c.url===url && c.options.method===method && (body===undefined || c.options.body===JSON.stringify(body)));
    assert.ok(call, url); assert.equal(call.options.headers['X-Host-Token'],'host');
  }
});
test('assignment requires a real desk and a nonempty whole priority',async()=>{
  const h=harness({data:[{id:'d',name:'Desk',enabled:true}]});
  const assignment={dataset:{assignment:'ticket'},values:{desk_id:'',priority:'2'}};
  h.context.document.querySelectorAll=s=>s==='[data-assignment]'?[assignment]:[];
  h.run("token='host'"); await h.run('host()');
  await assignment.onsubmit({preventDefault(){}});
  assert.equal(h.calls.filter(c=>c.url.endsWith('/assignment')).length,0);
  assert.match(h.element('#notice').textContent,/desk/i);
  assignment.values={desk_id:'d',priority:''};
  await assignment.onsubmit({preventDefault(){}});
  assert.equal(h.calls.filter(c=>c.url.endsWith('/assignment')).length,0);
  assert.match(h.element('#notice').textContent,/priority/i);
});
test('unassigned tickets prompt for a desk rather than offering unsupported removal',async()=>{
  const h=harness({data:[{id:'d',name:'Desk',enabled:true}]}); h.run("token='host'"); await h.run('host()');
  const html=h.element('#hostContent').innerHTML;
  assert.doesNotMatch(html,/>No desk<\/option>/);
  assert.match(html,/<select name="desk_id" required>/);
});
test('v3 status control disables invalid transitions',async()=>{
  const h=harness({data:[{id:'d',name:'Desk',enabled:true}]}); h.run("token='host'"); await h.run('host()');
  const html=h.element('#hostContent').innerHTML;
  assert.match(html, /<option disabled[^>]*>in_service<\/option>/);
  assert.match(html, /<option disabled[^>]*>completed<\/option>/);
});
test('upgrade conflict leaves queue usable and explains desks unavailable',async()=>{
  const h=harness({status:409,data:{detail:'Upgrade required'}}); h.run("token='host'"); await h.run('host()');
  assert.match(h.element('#hostContent').innerHTML,/upgrade/i); assert.match(h.element('#hostContent').innerHTML,/Sam/);
});
