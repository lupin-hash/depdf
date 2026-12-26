// Capacitor 8.7.2 still embeds legacy plugin replies in executable JavaScript.
// Keep the modern reply proxy untouched. Remove this patch once upstream
// delivers legacy replies as data. Fail on upstream drift for manual review.
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const root = path.resolve(__dirname, '../node_modules/@capacitor/android');
assert.equal(require(path.join(root, 'package.json')).version, '8.7.2',
  'Review the legacy Android callback patch when changing Capacitor');
const file = path.join(root, 'capacitor/src/main/java/com/getcapacitor/MessageHandler.java');
const source = fs.readFileSync(file, 'utf8');
const before = 'final String runScript = "window.Capacitor.fromNative(" + data.toString() + ")";';
const after = [
  'final String payload = data.toString();',
  '        final android.net.Uri origin = android.net.Uri.parse(bridge.getLocalUrl());',
  '        final WebView webView = this.webView;',
  '        webView.post(() -> webView.postWebMessage(new android.webkit.WebMessage("depdf:reply:" + payload), origin));',
].join('\n');
const original = [
  before,
  '        final WebView webView = this.webView;',
  '        webView.post(() -> webView.evaluateJavascript(runScript, null));',
].join('\n');
const normalized = source.replaceAll('\r\n', '\n');
if (!normalized.includes(after)) {
  assert.equal(normalized.split(original).length, 2, 'Unexpected Capacitor legacy callback source');
  fs.writeFileSync(file, normalized.replace(original, after));
}
