let deviceContextMenu = null;
let deviceContextTrigger = null;
let deviceContextDeviceId = null;
let deviceLongPress = null;
let deviceSuppressClick = null;

function deviceMenuPosition(device) {
    const lat = device?.last_latitude;
    const lng = device?.last_longitude;
    if (lat == null || lng == null || lat === '' || lng === '') return null;
    const latitude = Number(lat), longitude = Number(lng);
    return Number.isFinite(latitude) && Number.isFinite(longitude)
        && Math.abs(latitude) <= 90 && Math.abs(longitude) <= 180
        ? { latitude, longitude } : null;
}

function cancelDeviceLongPress() {
    if (deviceLongPress) clearTimeout(deviceLongPress.timer);
    deviceLongPress = null;
}

function setupDeviceCardMenu(card, device) {
    card.tabIndex = 0;
    card.setAttribute('role', 'group');
    card.setAttribute('aria-label', device.name || 'Tracker');
    card.setAttribute('aria-haspopup', 'menu');
    card.addEventListener('contextmenu', event => {
        event.preventDefault();
        if (deviceLongPress || ['touch', 'pen'].includes(event.pointerType)) {
            deviceSuppressClick = { id: device.id, until: Date.now() + 1200 };
        }
        cancelDeviceLongPress();
        openDeviceContextMenu(event, device.id, card);
    });
    card.addEventListener('keydown', event => {
        if (event.target !== card) return;
        if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) {
            event.preventDefault();
            openDeviceContextMenu(null, device.id, card);
        } else if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            selectDevice(device.id);
        }
    });
    card.addEventListener('pointerdown', event => {
        cancelDeviceLongPress();
        if (!['touch', 'pen'].includes(event.pointerType) || event.isPrimary === false
            || event.target.closest('button, a, input, select, textarea')) return;
        const press = { id: event.pointerId, x: event.clientX, y: event.clientY };
        press.timer = setTimeout(() => {
            if (deviceLongPress !== press) return;
            deviceLongPress = null;
            deviceSuppressClick = { id: device.id, until: Date.now() + 1200 };
            openDeviceContextMenu({ clientX: press.x, clientY: press.y }, device.id, card);
        }, 550);
        deviceLongPress = press;
    });
    card.addEventListener('pointermove', event => {
        if (deviceLongPress?.id === event.pointerId
            && Math.hypot(event.clientX - deviceLongPress.x, event.clientY - deviceLongPress.y) > 10) {
            cancelDeviceLongPress();
        }
    });
    card.addEventListener('click', event => {
        if (deviceSuppressClick?.id === device.id && Date.now() < deviceSuppressClick.until) {
            event.preventDefault();
            event.stopImmediatePropagation();
        }
    }, true);
}

function closeDeviceContextMenu(restoreFocus = false) {
    if (!deviceContextMenu) return;
    deviceContextMenu.hidden = true;
    deviceContextTrigger?.setAttribute('aria-expanded', 'false');
    if (restoreFocus) {
        const target = deviceContextTrigger?.isConnected ? deviceContextTrigger
            : document.getElementById(`device-card-${deviceContextDeviceId}`);
        target?.focus({ preventScroll: true });
    }
    deviceContextDeviceId = null;
}

function openDeviceContextMenu(event, deviceId, trigger = event?.currentTarget) {
    event?.preventDefault?.();
    event?.stopPropagation?.();
    cancelDeviceLongPress();
    const device = devices.find(d => d.id === Number(deviceId));
    if (!device) return;
    closeDeviceContextMenu();
    if (!deviceContextMenu) {
        deviceContextMenu = document.createElement('div');
        deviceContextMenu.id = 'deviceContextMenu';
        deviceContextMenu.className = 'device-context-menu';
        deviceContextMenu.setAttribute('role', 'menu');
        deviceContextMenu.addEventListener('keydown', event => {
            const items = [...deviceContextMenu.querySelectorAll('[role="menuitem"]:not(:disabled)')];
            const index = items.indexOf(document.activeElement);
            if (event.key === 'Escape') {
                event.preventDefault();
                event.stopPropagation();
                closeDeviceContextMenu(true);
            } else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
                event.preventDefault();
                const next = event.key === 'Home' ? 0 : event.key === 'End' ? items.length - 1
                    : (index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
                items[next]?.focus();
            } else if (event.key === 'Tab') closeDeviceContextMenu();
        });
        document.body.appendChild(deviceContextMenu);
    }
    deviceContextTrigger = trigger;
    deviceContextDeviceId = device.id;
    trigger?.setAttribute('aria-expanded', 'true');
    deviceContextMenu.replaceChildren();
    deviceContextMenu.setAttribute('aria-label', `Actions for ${device.name}`);
    const title = document.createElement('div');
    title.className = 'device-context-title';
    title.textContent = device.name;
    deviceContextMenu.appendChild(title);
    const actions = [
        { label: 'Rename', icon: 'pencil', allowed: hasPermission('view_management') && hasPermission('view_devices') && hasPermission('edit_devices'),
            run: () => openDeviceManagementAction(device.id, 'rename') },
        { label: 'Send command', icon: 'console', allowed: hasPermission('view_management') && hasPermission('view_devices') && hasPermission('send_commands'),
            disabled: device.is_active === false, run: () => openDeviceManagementAction(device.id, 'commands') },
        { label: 'Show address', icon: 'map-marker', disabled: !deviceMenuPosition(device),
            run: () => showDeviceMenuAddress(device.id) },
        { label: 'Show geofences', icon: 'vector-polygon', run: () => showDeviceGeofences(device.id) },
    ];
    actions.filter(action => action.allowed !== false).forEach(action => {
        const button = document.createElement('button');
        button.type = 'button';
        button.setAttribute('role', 'menuitem');
        button.disabled = Boolean(action.disabled);
        if (button.disabled) button.title = action.label === 'Show address' ? 'No position reported yet' : 'This tracker is disabled';
        const icon = document.createElement('i');
        icon.className = `mdi mdi-${action.icon}`;
        icon.setAttribute('aria-hidden', 'true');
        button.append(icon, document.createTextNode(action.label));
        button.addEventListener('click', () => {
            closeDeviceContextMenu();
            Promise.resolve().then(action.run).catch(error => showAlert({
                title: action.label, message: error.message || 'Please try again.', type: 'error',
            }));
        });
        deviceContextMenu.appendChild(button);
    });
    deviceContextMenu.hidden = false;
    const rect = trigger?.getBoundingClientRect();
    const keyboardClick = event?.type === 'click' && event.detail === 0;
    const x = (!keyboardClick ? event?.clientX : null) ?? rect?.left ?? 12;
    const y = (!keyboardClick ? event?.clientY : null) ?? rect?.bottom ?? 12;
    deviceContextMenu.style.left = `${Math.max(8, Math.min(x, window.innerWidth - deviceContextMenu.offsetWidth - 8))}px`;
    deviceContextMenu.style.top = `${Math.max(8, Math.min(y, window.innerHeight - deviceContextMenu.offsetHeight - 8))}px`;
    deviceContextMenu.querySelector('[role="menuitem"]:not(:disabled)')?.focus({ preventScroll: true });
}

function openDeviceManagementAction(deviceId, action) {
    window.location.assign(`management.html?device=${encodeURIComponent(deviceId)}&action=${action}#devices`);
}

async function showDeviceMenuAddress(deviceId) {
    const device = devices.find(d => d.id === deviceId);
    const position = deviceMenuPosition(device);
    if (!position) throw new Error('No position reported yet.');
    await selectDevice(deviceId, { zoom: false });
    const marker = markers[deviceId];
    if (!marker) throw new Error('The tracker is not on the map yet. Please try again.');
    const open = async () => {
        marker.openPopup();
        await showTrackerAddress(deviceId, position.latitude, position.longitude);
    };
    if (clusterGroup && typeof clusterGroup.zoomToShowLayer === 'function') {
        await new Promise(resolve => clusterGroup.zoomToShowLayer(marker, resolve));
    }
    await open();
}

document.addEventListener('pointerup', cancelDeviceLongPress);
document.addEventListener('pointercancel', cancelDeviceLongPress);
document.addEventListener('pointerdown', event => {
    if (event.isPrimary === false) cancelDeviceLongPress();
    if (deviceContextMenu && !deviceContextMenu.contains(event.target)) closeDeviceContextMenu();
});
document.addEventListener('scroll', event => {
    cancelDeviceLongPress();
    if (event?.target && deviceContextMenu?.contains(event.target)) return;
    closeDeviceContextMenu();
}, true);
window.addEventListener('resize', () => { cancelDeviceLongPress(); closeDeviceContextMenu(); });
window.addEventListener('blur', () => { cancelDeviceLongPress(); closeDeviceContextMenu(); });
