const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
test('adding a field focuses its label and buttons identify their field', async () => {
  const elements = {};
  let focused = '';
  const element = id => elements[id] ||= {hidden:true, value:id === '[name="template"]' ? 'event' : '', innerHTML:'', textContent:'', focus(){focused=id;}};
  const context = vm.createContext({document:{querySelector:element, querySelectorAll:()=>[],hidden:false}, location:{search:''}, URLSearchParams, setInterval:()=>{}, console, crypto:{randomUUID:()=> '123'},
    fetch: async url => ({ok:true, json: async () => url === '/api/templates' ? [{id:'event',name:'Event',fields:[{id:'server',label:'<Server>',type:'text',required:true}]}] : null})});
  vm.runInContext(fs.readFileSync('gathringg/static/visitor-shared.js','utf8'), context);
  vm.runInContext(fs.readFileSync('gathringg/static/app.js','utf8'), context);
  await vm.runInContext('setup(hostGeneration)', context);
  assert.match(element('#fields').innerHTML, /aria-label="Remove field 1: &lt;Server&gt;"/);
  element('#add').onclick();
  assert.equal(focused, '[data-i="1"][data-key="label"]');
});
