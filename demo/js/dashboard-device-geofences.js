let deviceGeofenceFilter = null;
let deviceGeofenceRequest = 0;
let deviceGeofenceDialog = null;
let deviceGeofenceBanner = null;

function deviceGeofenceMatches(geofence, deviceId) {
    return geofence.is_active !== false
        && (geofence.device_id == null || Number(geofence.device_id) === Number(deviceId));
}

function ensureDeviceGeofenceView() {
    if (deviceGeofenceDialog) return;
    deviceGeofenceDialog = document.createElement('dialog');
    deviceGeofenceDialog.className = 'device-geofences-dialog';
    deviceGeofenceDialog.setAttribute('aria-labelledby', 'deviceGeofencesTitle');
    deviceGeofenceDialog.innerHTML = `
        <header><h2 id="deviceGeofencesTitle">Geofences</h2>
            <button type="button" class="btn btn-sm btn-secondary" data-close aria-label="Close geofences">×</button></header>
        <p>Geofences assigned to this tracker, plus geofences that apply to all trackers.</p>
        <div data-status role="status"></div>
        <ul class="device-geofence-list"></ul>
        <footer><button type="button" class="btn btn-secondary" data-fit>Show all on map</button>
            <button type="button" class="btn btn-secondary" data-reset>Clear device filter</button></footer>`;
    deviceGeofenceDialog.querySelector('[data-close]').onclick = () => deviceGeofenceDialog.close();
    deviceGeofenceDialog.querySelector('[data-reset]').onclick = clearDeviceGeofenceFilter;
    deviceGeofenceDialog.querySelector('[data-fit]').onclick = () => {
        deviceGeofenceDialog.close();
        fitDeviceGeofences();
    };
    deviceGeofenceDialog.addEventListener('click', event => {
        if (event.target !== deviceGeofenceDialog) return;
        const rect = deviceGeofenceDialog.getBoundingClientRect();
        if (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom) {
            deviceGeofenceDialog.close();
        }
    });
    deviceGeofenceDialog.addEventListener('close', () => {
        document.getElementById(`device-card-${deviceGeofenceDialog.dataset.deviceId}`)?.focus({ preventScroll: true });
    });
    document.body.appendChild(deviceGeofenceDialog);
    deviceGeofenceBanner = document.createElement('div');
    deviceGeofenceBanner.className = 'device-geofence-banner';
    deviceGeofenceBanner.hidden = true;
    const label = document.createElement('span');
    const reset = document.createElement('button');
    reset.type = 'button';
    reset.textContent = 'Clear filter';
    reset.onclick = clearDeviceGeofenceFilter;
    deviceGeofenceBanner.append(label, reset);
    document.querySelector('.main-content').appendChild(deviceGeofenceBanner);
}

async function showDeviceGeofences(deviceId) {
    const device = devices.find(d => d.id === deviceId);
    if (!device || !_map || !_geofenceLayer) return;
    if (_drawControl || _editingLayer || _pendingCoords) {
        showAlert({ title: 'Geofences', message: 'Finish drawing or editing the current geofence first.', type: 'info' });
        return;
    }
    ensureDeviceGeofenceView();
    const request = ++deviceGeofenceRequest;
    deviceGeofenceFilter = { id: device.id, name: device.name };
    deviceGeofenceDialog.dataset.deviceId = device.id;
    deviceGeofenceDialog.querySelector('h2').textContent = `Geofences — ${device.name}`;
    deviceGeofenceDialog.querySelector('[data-status]').textContent = 'Loading geofences…';
    deviceGeofenceDialog.querySelector('ul').replaceChildren();
    deviceGeofenceDialog.querySelector('[data-fit]').disabled = true;
    deviceGeofenceBanner.querySelector('span').textContent = `Geofences: ${device.name}`;
    deviceGeofenceBanner.hidden = false;
    if (!deviceGeofenceDialog.open) deviceGeofenceDialog.showModal();
    // The existing endpoint enforces owner/company/admin visibility on the server.
    const loaded = await reloadGeofences();
    if (request !== deviceGeofenceRequest) return;
    const fences = _geofences.filter(gf => deviceGeofenceMatches(gf, device.id));
    const status = deviceGeofenceDialog.querySelector('[data-status]');
    status.textContent = !loaded ? 'Could not load geofences. Close this view and try again.'
        : fences.length ? `${fences.length} geofence${fences.length === 1 ? '' : 's'} available to your account.`
            : 'No geofences available for this tracker. Geofences with no specific tracker apply to all trackers.';
    fences.forEach(geofence => {
        const row = document.createElement('li');
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'device-geofence-row';
        const name = document.createElement('strong');
        name.textContent = geofence.name;
        const detail = document.createElement('span');
        detail.textContent = geofence.device_id == null ? 'All trackers' : 'This tracker';
        const alerts = [];
        if (geofence.alert_on_enter) alerts.push('enter');
        if (geofence.alert_on_exit) alerts.push('exit');
        if (alerts.length) detail.textContent += ` · ${alerts.join(' / ')} alerts`;
        button.append(name, detail);
        button.disabled = !geofence.coordinates?.length;
        button.onclick = () => {
            deviceGeofenceDialog.close();
            fitDeviceGeofences(geofence.id);
        };
        row.appendChild(button);
        deviceGeofenceDialog.querySelector('ul').appendChild(row);
    });
    deviceGeofenceDialog.querySelector('[data-fit]').disabled = !fences.some(gf => gf.coordinates?.length);
    if (loaded) fitDeviceGeofences();
}

function fitDeviceGeofences(geofenceId = null) {
    const layer = geofenceId == null ? _geofenceLayer
        : _geofenceLayer.getLayers().find(candidate => candidate._geofenceId === geofenceId);
    const bounds = layer?.getBounds?.();
    if (!bounds?.isValid()) return;
    _map.fitBounds(bounds, {
        paddingTopLeft: [getSidebarOffset() + 24, getHeaderOffset() + 24],
        paddingBottomRight: [24, getSidebarBottomOffset() + 24], maxZoom: 16,
    });
}

function clearDeviceGeofenceFilter() {
    ++deviceGeofenceRequest;
    deviceGeofenceFilter = null;
    if (deviceGeofenceDialog?.open) deviceGeofenceDialog.close();
    if (deviceGeofenceBanner) deviceGeofenceBanner.hidden = true;
    if (_geofenceLayer) _renderAll();
}
