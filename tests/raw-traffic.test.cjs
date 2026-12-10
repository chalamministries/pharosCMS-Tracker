const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function page() {
    const nodes = new Map();
    const node = id => {
        if (!nodes.has(id)) nodes.set(id, { value: '', textContent: '', innerHTML: '', attributes: {},
            setAttribute(k, v) { this.attributes[k] = v; } });
        return nodes.get(id);
    };
    const context = { console, URLSearchParams, setTimeout, clearTimeout,
        localStorage: { getItem: key => key === 'is_admin' ? 'true' : null },
        window: { addEventListener() {} },
        document: { addEventListener() {}, getElementById: node },
        RoutarioTables: { stateRow: text => text },
    };
    vm.createContext(context);
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/js/ui-utils.js'), 'utf8'), context);
    context.RoutarioUI = context.window.RoutarioUI;
    context.RoutarioTables = context.window.RoutarioTables;
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/js/reports.js'), 'utf8'), context);
    vm.runInContext('renderRuntimeLogSummary = () => {}; _logTime = s => s;', context);
    return { context, node, run: code => vm.runInContext(code, context) };
}

test('raw-only view keeps every receive, excludes other logs, and escapes packet markup', () => {
    const p = page();
    p.run(`_runtimeLogRows = [
        {timestamp:'1',level:'debug',logger:'tracker.raw',message:'<img src=x onerror=alert(1)>'},
        {timestamp:'2',level:'info',logger:'normal',message:'ordinary log'},
        {timestamp:'3',level:'debug',logger:'tracker.raw',message:'<img src=x onerror=alert(1)>'}];
        _runtimeLogLevelFilter = 'error'; toggleRuntimeRawTraffic();`);
    const html = p.node('runtimeLogTableBody').innerHTML;
    assert.equal((html.match(/&lt;img/g) || []).length, 2);
    assert.ok(!html.includes('<img'));
    assert.ok(!html.includes('ordinary log'));
    assert.equal(p.node('runtimeRawTrafficButton').attributes['aria-pressed'], 'true');
    assert.equal(p.run('_runtimeLogLevelFilter'), '');
});

test('tracker ID search works in raw-only view', () => {
    const p = page();
    p.node('runtimeLogSearch').value = '7026187754';
    p.run(`_runtimeLogRows = [
        {timestamp:'1',level:'debug',logger:'tracker.raw',message:'*HQ,7026187754,LINK#'},
        {timestamp:'2',level:'debug',logger:'tracker.raw',message:'*HQ,9876543210,LINK#'}];
        toggleRuntimeRawTraffic();`);
    assert.match(p.node('runtimeLogTableBody').innerHTML, /7026187754/);
    assert.doesNotMatch(p.node('runtimeLogTableBody').innerHTML, /9876543210/);
});

test('capture status explains the current state and bounded volatile retention', () => {
    const p = page();
    p.run('updateRuntimeRawCaptureStatus()');
    assert.equal(p.node('runtimeRawCaptureButton').textContent, 'Start capture');
    assert.match(p.node('runtimeRawCaptureStatus').textContent, /Capture off/);
    p.run('_runtimeLogDebugMode = true; updateRuntimeRawCaptureStatus()');
    assert.equal(p.node('runtimeRawCaptureButton').textContent, 'Stop capture');
    assert.match(p.node('runtimeRawCaptureStatus').textContent, /Debug Mode/);
    assert.match(p.node('runtimeRawCaptureStatus').textContent, /4 KB/);
    assert.match(p.node('runtimeRawCaptureStatus').textContent, /memory only/);
});
