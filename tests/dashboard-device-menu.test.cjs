const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = file => fs.readFileSync(path.join(__dirname, '../web/js', file), 'utf8');

class Element {
    constructor() {
        this.children = []; this.events = {}; this.style = {}; this.attributes = {};
        this.offsetWidth = 240; this.offsetHeight = 220; this.isConnected = true;
    }
    setAttribute(key, value) { this.attributes[key] = value; }
    addEventListener(name, handler) { this.events[name] = handler; }
    appendChild(child) { this.children.push(child); return child; }
    append(...children) { this.children.push(...children); }
    replaceChildren() { this.children = []; }
    focus() { this.focused = true; }
    closest() { return null; }
    contains(child) { return child === this || this.children.includes(child); }
    querySelectorAll() { return this.children.filter(c => c.attributes?.role === 'menuitem' && !c.disabled); }
    querySelector() { return this.querySelectorAll()[0]; }
    getBoundingClientRect() { return { left: 20, bottom: 80 }; }
}

function menuHarness(permissions = ['view_management', 'view_devices', 'edit_devices', 'send_commands']) {
    const timers = new Map(), docEvents = {}, calls = [];
    let timerId = 0;
    const body = new Element();
    const context = vm.createContext({
        document: {
            body, createElement: () => new Element(), createTextNode: text => ({ text }),
            addEventListener: (name, handler) => { docEvents[name] = handler; },
        },
        window: { innerWidth: 390, innerHeight: 844, addEventListener() {}, location: { assign: url => calls.push(url) } },
        devices: [{ id: 7, name: 'Tracker <A>', last_latitude: 0, last_longitude: 0 }],
        hasPermission: permission => permissions.includes(permission),
        setTimeout: callback => { timers.set(++timerId, callback); return timerId; },
        clearTimeout: id => timers.delete(id), Date,
        selectDevice: (...args) => calls.push(args),
    });
    vm.runInContext(source('dashboard-device-menu.js'), context);
    const card = new Element();
    context.setupDeviceCardMenu(card, context.devices[0]);
    return { context, card, timers, docEvents, calls, body };
}

const touch = (overrides = {}) => ({
    pointerType: 'touch', isPrimary: true, pointerId: 1, clientX: 30, clientY: 80,
    target: new Element(), ...overrides,
});

test('long press opens menu and suppresses the trailing selection click', () => {
    const h = menuHarness();
    h.card.events.pointerdown(touch());
    [...h.timers.values()][0]();
    const menu = h.body.children[0];
    assert.equal(menu.hidden, false);
    assert.equal(menu.attributes['aria-label'], 'Actions for Tracker <A>');
    let suppressed = false;
    h.card.events.click({ preventDefault() {}, stopImmediatePropagation() { suppressed = true; } });
    assert.equal(suppressed, true);
    assert.equal(h.calls.length, 0);
});

test('swipe, scroll, release and second touch cancel long press', () => {
    for (const cancel of [
        h => h.card.events.pointermove(touch({ clientY: 110 })),
        h => h.docEvents.scroll(),
        h => h.docEvents.pointerup(),
        h => h.docEvents.pointercancel(),
        h => h.docEvents.pointerdown(touch({ isPrimary: false })),
    ]) {
        const h = menuHarness();
        h.card.events.pointerdown(touch());
        cancel(h);
        assert.equal(h.timers.size, 0);
        assert.equal(h.body.children.length, 0);
    }
});

test('buttons and secondary pointers do not start a long press', () => {
    const h = menuHarness();
    h.card.events.pointerdown(touch({ target: { closest: () => ({}) } }));
    h.card.events.pointerdown(touch({ isPrimary: false }));
    assert.equal(h.timers.size, 0);
});

test('native touch context menu also suppresses the trailing selection click', () => {
    const h = menuHarness();
    h.card.events.pointerdown(touch());
    h.card.events.contextmenu(touch({ preventDefault() {} }));
    assert.equal(h.timers.size, 0);
    let suppressed = false;
    h.card.events.click({ preventDefault() {}, stopImmediatePropagation() { suppressed = true; } });
    assert.equal(suppressed, true);
});

test('scrolling inside a short menu keeps it open; outside pointer dismisses it', () => {
    const h = menuHarness();
    h.context.openDeviceContextMenu(null, 7, h.card);
    const menu = h.body.children[0];
    h.docEvents.scroll({ target: menu });
    assert.equal(menu.hidden, false);
    h.docEvents.pointerdown({ target: new Element() });
    assert.equal(menu.hidden, true);
});

test('right click opens menu clamped to the mobile viewport', () => {
    const h = menuHarness();
    let prevented = false;
    h.card.events.contextmenu({ clientX: 380, clientY: 840, preventDefault() { prevented = true; } });
    const menu = h.body.children[0];
    assert.equal(prevented, true);
    assert.equal(menu.style.left, '142px');
    assert.equal(menu.style.top, '616px');
    assert.deepEqual(menu.children.slice(1).map(button => button.children[1].text),
        ['Rename', 'Send command', 'Show address', 'Show geofences']);
    assert.equal(menu.children[3].disabled, false); // Equator/prime meridian are real positions.
});

test('menu honors permissions and disables address without a position', () => {
    const h = menuHarness([]);
    h.context.devices[0].last_latitude = null;
    h.context.openDeviceContextMenu(null, 7, h.card);
    const buttons = h.body.children[0].children.slice(1);
    assert.deepEqual(buttons.map(button => button.children[1].text), ['Show address', 'Show geofences']);
    assert.equal(buttons[0].disabled, true);
});

test('Escape restores trigger focus and keyboard shortcut opens the menu', () => {
    const h = menuHarness();
    h.card.events.keydown({ target: h.card, key: 'F10', shiftKey: true, preventDefault() {} });
    const menu = h.body.children[0];
    menu.events.keydown({ key: 'Escape', preventDefault() {}, stopPropagation() {} });
    assert.equal(menu.hidden, true);
    assert.equal(h.card.focused, true);
});

test('address action expands a cluster and reuses the existing geocoder', async () => {
    const h = menuHarness();
    const actions = [];
    h.context.markers = { 7: { openPopup() { actions.push('popup'); } } };
    h.context.clusterGroup = { zoomToShowLayer(marker, done) { actions.push('expand'); done(); } };
    h.context.showTrackerAddress = (...args) => actions.push(args);
    await h.context.showDeviceMenuAddress(7);
    assert.deepEqual(actions, ['expand', 'popup', [7, 0, 0]]);
});

test('device geofence filter includes global fences, excludes unrelated and inactive fences', () => {
    const context = vm.createContext({});
    vm.runInContext(source('dashboard-device-geofences.js'), context);
    assert.equal(context.deviceGeofenceMatches({ device_id: null }, 7), true);
    assert.equal(context.deviceGeofenceMatches({ device_id: 7 }, 7), true);
    assert.equal(context.deviceGeofenceMatches({ device_id: 8 }, 7), false);
    assert.equal(context.deviceGeofenceMatches({ device_id: 7, is_active: false }, 7), false);
});

test('map uses the device filter and restores the normal owner filter when cleared', () => {
    const rendered = [];
    const context = vm.createContext({
        localStorage: { getItem: () => '10' },
        _geofenceLayer: { clearLayers() { rendered.length = 0; } },
        _geofences: [
            { id: 1, device_id: null, user_id: 10, coordinates: [[0, 0]] },
            { id: 2, device_id: 7, user_id: 20, coordinates: [[0, 0]] },
            { id: 3, device_id: 8, user_id: 10, coordinates: [[0, 0]] },
        ],
        _canAssignOwner: () => true, _showAllUsersGeofences: false,
        _addLayerToMap: fence => rendered.push(fence.id),
    });
    vm.runInContext(source('dashboard-device-geofences.js'), context);
    const render = source('dashboard-geofences.js').split('function _renderAll()')[1].split('function toggleAllUsersGeofences()')[0];
    vm.runInContext(`function _renderAll()${render}`, context);
    vm.runInContext('deviceGeofenceFilter = { id: 7 }; _renderAll();', context);
    assert.deepEqual(rendered, [1, 2]);
    context.clearDeviceGeofenceFilter();
    assert.deepEqual(rendered, [1, 3]);
});

function managementHarness(action, permissions = true, device = { id: 7 }) {
    const opened = [], messages = [];
    const context = vm.createContext({
        URL, window: { location: { href: `http://localhost/management.html?device=7&action=${action}#devices` },
            history: { replaceState() {} } },
        devices: [device], hasPermission: () => permissions,
        fetchDeviceCommandSupport: async () => ({ supports_commands: true }),
        openCommandModal: id => opened.push(['commands', id]),
        openDeviceModal: (...args) => opened.push(args),
        requestAnimationFrame() {}, showAlert: message => messages.push(message),
    });
    const code = source('device-management.js').split('async function openDeviceActionFromUrl()')[1].split('// ── API Loaders')[0];
    vm.runInContext(`async function openDeviceActionFromUrl()${code}`, context);
    return { context, opened, messages };
}

test('device command deep link reuses the existing modal after checking protocol support', async () => {
    const h = managementHarness('commands');
    await h.context.openDeviceActionFromUrl();
    assert.deepEqual(h.opened, [['commands', 7]]);
});

test('rename deep link opens the general tab; denied and disabled commands do not open', async () => {
    const rename = managementHarness('rename');
    await rename.context.openDeviceActionFromUrl();
    assert.deepEqual(rename.opened, [[7, 'general']]);
    for (const h of [managementHarness('commands', false), managementHarness('commands', true, { id: 7, is_active: false })]) {
        await h.context.openDeviceActionFromUrl();
        assert.equal(h.opened.length, 0);
        assert.equal(h.messages.length, 1);
    }
});

test('deep link cannot open a tracker outside the loaded account list', async () => {
    const h = managementHarness('commands', true, { id: 8 });
    await h.context.openDeviceActionFromUrl();
    assert.equal(h.opened.length, 0);
    assert.equal(h.messages.length, 1);
});
