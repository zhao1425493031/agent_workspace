const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const context = {window: {}, document: {addEventListener() {}}};
vm.createContext(context);
vm.runInContext(fs.readFileSync('frontend/assets/js/chat-ui.js', 'utf8'), context);
const markdown = context.window.WorkspaceChat.markdown;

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
