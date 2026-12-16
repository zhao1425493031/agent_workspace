const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const context = {window: {}, document: {addEventListener() {}}, requestAnimationFrame() {return 1;},cancelAnimationFrame() {}};
vm.createContext(context);
vm.runInContext(fs.readFileSync('frontend/assets/js/chat-ui.js', 'utf8'), context);
vm.runInContext(fs.readFileSync('frontend/assets/js/smooth-stream.js', 'utf8'), context);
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
  assert.deepEqual(Array.from(items,i=>i.type),['message','activity','message','file']);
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

function pacedStream() {
  let clock=0, nextId=0;
  const frames=new Map(), outputs=[];
  const stream=context.window.createSmoothStream({onText:t=>outputs.push(t),now:()=>clock,
    request:fn=>{frames.set(++nextId,fn);return nextId;},cancel:id=>frames.delete(id),instant:()=>false});
  return {stream,outputs,advance(ms=16){clock+=ms;const work=[...frames.values()];frames.clear();work.forEach(fn=>fn(clock));},
    drain(){for(let i=0;i<200 && frames.size;i++)this.advance();assert.equal(frames.size,0);}};
}
test('large network bursts reveal progressively and preserve Unicode', () => {
  const p=pacedStream(), text='平滑输出🙂'.repeat(40);
  p.stream.append(text);p.advance();
  assert.ok(p.outputs[0].length>0 && p.outputs[0].length<text.length);
  p.drain();assert.equal(p.outputs.at(-1),text);
  assert.ok(p.outputs.every(s=>!/[\uD800-\uDBFF]$/.test(s)));
});
test('finish waits for visible text and reset cancels old output', () => {
  const p=pacedStream();let finished=false;
  p.stream.append('这段文字必须先完整显示，再宣布完成。');
  p.stream.finish(()=>finished=true);assert.equal(finished,false);
  p.drain();assert.equal(finished,true);
  p.stream.append('旧会话的尾部');p.stream.reset();const count=p.outputs.length;
  p.advance();assert.equal(p.outputs.length,count);
});

test('onboarding dialog markup exists in index.html', () => {
  const html = fs.readFileSync('frontend/index.html', 'utf8');
  assert.ok(html.includes('id="onboarding-dialog"'));
  assert.ok(html.includes('id="export-me-btn"'));
  assert.ok(html.includes('id="reencrypt-secrets-btn"'));
  assert.ok(html.includes('id="approval-matrix-btn"'));
  assert.ok(html.includes('id="settings-advanced"'));
  assert.ok(html.includes('settings-stack'));
});
test('authoritative final content catches up without dropping queued characters', () => {
  const p=pacedStream();p.stream.append('你好');p.advance();
  p.stream.replace('你好，完整答案。');p.drain();assert.equal(p.outputs.at(-1),'你好，完整答案。');
});

test('memory_inject events project as memory nodes', () => {
  const items = project(
    [{id:'u',role:'user',content:'hi',created_at:'2026-12-16T01:00:00Z'}],
    [{seq:1,event_type:'memory_inject',created_at:'2026-12-16T01:00:01Z',title:'参考记忆',payload:{items:[{id:'m1',title:'偏好',score:0.9}]}}],
    [],
    'running'
  );
  assert.ok(items.some((n) => n.type === 'memory'));
  assert.equal(items.find((n) => n.type === 'memory').items[0].title, '偏好');
});

test('hitl-box is retired in index markup', () => {
  const html = fs.readFileSync('frontend/index.html', 'utf8');
  assert.ok(html.includes('hitl-box retired') || html.includes('请在下方输入框回复'));
  assert.ok(html.includes('id="hitl-box"') && html.includes('aria-hidden="true"'));
});
