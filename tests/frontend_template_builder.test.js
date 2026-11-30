const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

test('builder uses server template fields and offers descriptions and long text', async () => {
  const elements = {};
  const element = id => elements[id] ||= {hidden:true, value:id === '[name="template"]' ? 'event' : '', innerHTML:'', textContent:''};
  const context = vm.createContext({document:{querySelector:element, querySelectorAll:()=>[],hidden:false}, location:{search:''}, URLSearchParams, setInterval:()=>{}, console,
    fetch: async url => ({ok:true, json: async () => url === '/api/templates' ? [{id:'event',name:'Event',fields:[{id:'server',label:'Server field',type:'text',required:true}]}] : null})});
  vm.runInContext(fs.readFileSync('gathringg/static/visitor-shared.js','utf8'), context);
  vm.runInContext(fs.readFileSync('gathringg/static/app.js','utf8'), context);
  await vm.runInContext('setup(hostGeneration)', context);
  assert.match(element('#fields').innerHTML, /Server field/);
  assert.match(element('#fields').innerHTML, /textarea/);
  assert.match(element('#fields').innerHTML, /data-key="description"/);
});
