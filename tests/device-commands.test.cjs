const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

function commandForm(format, interval, valid = true) {
    const alerts = [];
    const inputs = [
        { dataset: { key: 'format', required: 'true' }, type: 'select-one', value: format,
            checkValidity: () => format !== '' },
        { dataset: { key: 'interval', required: 'true' }, type: 'number', value: interval,
            checkValidity: () => valid },
    ];
    const context = vm.createContext({
        document: { querySelectorAll: () => inputs },
        showAlert: (...args) => alerts.push(args),
    });
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../web/js/device-commands.js'), 'utf8'), context);
    vm.runInContext("commandInfo = { set_interval: { fields: [{ key: 'format' }, { key: 'interval' }] } };", context);
    return {
        payload: vm.runInContext("_buildPayloadForSelectedCommand('set_interval')", context),
        alerts,
    };
}

test('interval form sends structured fields rather than a command-prefixed string', () => {
    const result = commandForm('d1', '60');
    assert.deepEqual(JSON.parse(result.payload), { format: 'd1', interval: 60 });
    assert.equal(result.alerts.length, 0);
});

test('interval form requires an explicit firmware format', () => {
    const result = commandForm('', '60');
    assert.equal(result.payload, null);
    assert.equal(result.alerts.length, 1);
});

test('interval form stops on invalid numeric input', () => {
    const result = commandForm('xt', '30.5', false);
    assert.equal(result.payload, null);
    assert.equal(result.alerts.length, 1);
});
