const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const context = {window: {}, document: {addEventListener() {}}};
vm.createContext(context);
vm.runInContext(fs.readFileSync('frontend/assets/js/chat-ui.js', 'utf8'), context);
const markdown = context.window.WorkspaceChat.markdown;
vm.runInContext(fs.readFileSync('frontend/assets/js/timeline-ui.js', 'utf8'), context);
const project = context.window.WorkspaceChat.project;

test('Markdown escapes raw HTML and unsafe link protocols', () => {
  const output = markdown('<img src=x onerror=alert(1)>\n[x](javascript:alert(1))');
  assert.ok(!output.includes('<img'));
  assert.ok(!output.includes('href="javascript:'));
  assert.ok(output.includes('&lt;img'));
});
test('code stays escaped and supports copying', () => {
  const output = markdown('```html\n<script>alert(1)</script>\n```');
  assert.ok(output.includes('&lt;script&gt;'));
  assert.ok(!output.includes('<script>'));
  assert.ok(output.includes('copy-code'));
});
test('tables and source links render structured markup', () => {
  const output = markdown('| 名称 | 用途 |\n| --- | --- |\n| 列表 | 顺序 |\n\n[来源](https://example.org/page)');
  assert.ok(output.includes('<table>') && output.includes('<th>'));
  assert.ok(output.includes('rel="noopener noreferrer"'));
});

test('timeline interleaves user, tool execution, file and final reply', () => {
  const messages = [{id:'u',role:'user',content:'make page',created_at:'2026-12-14T01:00:00Z'},
    {id:'a',role:'assistant',content:'done',created_at:'2026-12-14T01:00:04Z'}];
  const events = [{seq:1,event_type:'tool_call',created_at:'2026-12-14T01:00:01Z',payload:{tool:'write_file'}},
    {seq:2,event_type:'tool_result',created_at:'2026-12-14T01:00:02Z',payload:{tool:'write_file',ok:true},content:'saved'}];
  const items = project(messages,events,[{id:'f',name:'page.html',created_at:'2026-12-14T01:00:03Z'}],'completed');
  assert.deepEqual(Array.from(items,i=>i.type),['message','activity','file','message']);
  assert.equal(items[1].state,'done');
  assert.equal(items[1].duration,1);
});
test('interrupted and failed tools retain distinct outcomes', () => {
  const events = [{seq:1,event_type:'tool_call',payload:{tool:'fetch_url'},created_at:'2026-12-14T01:00:00Z'},
    {seq:2,event_type:'tool_result',payload:{tool:'fetch_url',ok:false},created_at:'2026-12-14T01:00:01Z'},
    {seq:3,event_type:'tool_call',payload:{tool:'write_file'},created_at:'2026-12-14T01:00:02Z'}];
  const items=project([],events,[],'cancelled');
  assert.equal(items[0].state,'failed');
  assert.equal(items[1].state,'interrupted');
});
test('updated artifact uses its latest activity position without duplication', () => {
  const events=[{seq:1,event_type:'artifact',created_at:'2026-12-14T01:00:01Z',payload:{artifact_id:'f'}},
    {seq:2,event_type:'artifact',created_at:'2026-12-14T01:00:05Z',payload:{artifact_id:'f'}}];
  const items=project([{id:'u',role:'user',created_at:'2026-12-14T01:00:03Z'}],events,
    [{id:'f',name:'page.html',created_at:'2026-12-14T01:00:01Z'}],'completed');
  assert.equal(items.length,2);
  assert.equal(items[1].type,'file');
});
