const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
test('descriptions are linked to each control with safe unique identifiers in both shells', () => {
  const c = vm.createContext({});
  vm.runInContext(fs.readFileSync('gathringg/static/visitor-shared.js','utf8'), c);
  const visitor = vm.runInContext('VisitorShared', c);
  for (const shell of ['host','visitor']) {
    for (const type of ['text','textarea','dropdown','radio','checkbox']) {
      const html = visitor.registration([{id:'x"<',label:'<label>',type,required:false,description:'<help>',options:['one','two']}], shell);
      const id = html.match(/<p id="([^"]+)">&lt;help&gt;<\/p>/)?.[1];
      assert.ok(id);
      assert.match(id, /^[a-zA-Z][a-zA-Z0-9_-]*$/);
      const controls = [...html.matchAll(/<(?:input|select|textarea)\b[^>]*>/g)];
      assert.equal(controls.length, type === 'radio' ? 2 : 1);
      for (const control of controls) assert.ok(control[0].includes(`aria-describedby="${id}"`));
      assert.doesNotMatch(html, /<help>/);
    }
  }
});
