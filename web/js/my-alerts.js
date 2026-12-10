/* Personal rules are scoped to the signed-in user by the server. */
const personalAlerts = {deviceId:null, definitions:{}, rules:[], geofences:[], editingId:null, emailEnabled:false, loading:0};
const alertEl = id => document.getElementById(id);
const alertEscape = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function alertStatus(message, error=false) {
    alertEl('alertStatus').textContent = message;
    alertEl('alertStatus').classList.toggle('error', error);
}
async function personalApi(path, options) {
    const response = await apiFetch(`${API_BASE}/alerts/${path}`, options);
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Please check the alert fields and try again.');
    return data;
}
function personalRulePath(id) {
    return `devices/${personalAlerts.deviceId}/my-rules${id == null ? '' : '/' + id}`;
}
function renderPersonalParams(params={}) {
    const definition = personalAlerts.definitions[alertEl('ruleType').value];
    alertEl('ruleDescription').textContent = definition?.description || '';
    alertEl('ruleParams').replaceChildren();
    for (const field of definition?.fields || []) {
        const value = params[field.key] ?? field.default;
        if (field.show_if) {
            const selected = params[field.show_if.key] ?? definition.fields.find(f => f.key === field.show_if.key)?.default;
            if (!(field.show_if.values || [field.show_if.value]).map(String).includes(String(selected))) continue;
        }
        const label = document.createElement('label');
        label.htmlFor = 'param-' + field.key;
        label.textContent = field.label + (field.unit ? ` (${field.unit})` : '');
        let input;
        const options = field.key === 'geofence_id' ? personalAlerts.geofences.map(g=>({value:g.id,label:g.name})) : field.options;
        if (field.field_type === 'select' || options?.length) {
            input = document.createElement('select');
            if (field.key === 'geofence_id') input.add(new Option('Choose a geofence', ''));
            for (const option of options || []) input.add(new Option(option.label, option.value));
            input.value = value ?? '';
        } else {
            input = document.createElement('input');
            input.type = field.field_type === 'number' ? 'number' : field.field_type === 'checkbox' ? 'checkbox' : 'text';
            if (input.type === 'checkbox') input.checked = !!value;
            else input.value = value ?? '';
            if (input.type === 'number') { input.min=field.min_value; input.max=field.max_value; input.step='any'; }
        }
        input.id = label.htmlFor;
        input.dataset.param = field.key;
        input.dataset.kind = field.key === 'geofence_id' ? 'number' : field.field_type;
        input.required = field.required && input.type !== 'checkbox';
        if (input.type !== 'checkbox') input.className='form-input';
        input.addEventListener('change',()=>{
            if (field.updates_field) { const target=document.getElementById('param-'+field.updates_field);const chosen=field.options?.find(o=>String(o.value)===input.value);if(target && chosen?.threshold!=null)target.value=chosen.threshold; }
            if (definition.fields.some(f=>f.show_if?.key===field.key)) renderPersonalParams(readPersonalParams());
        });
        alertEl('ruleParams').append(label,input);
        if (field.key === 'geofence_id' && !personalAlerts.geofences.length) { const help=document.createElement('p');help.className='form-help';help.textContent='No geofences are available. Ask your administrator to assign a geofence to this tracker.';alertEl('ruleParams').append(help); }
        if (field.help_text) { const help=document.createElement('p');help.className='form-help';help.textContent=field.help_text;alertEl('ruleParams').append(help); }
    }
}
function readPersonalParams() {
    const result={};
    alertEl('ruleParams').querySelectorAll('[data-param]').forEach(input=>{
        result[input.dataset.param]=input.type==='checkbox' ? input.checked : input.dataset.kind==='number' && input.value!=='' ? Number(input.value) : input.value;
    });
    return result;
}
function resetPersonalForm() {
    personalAlerts.editingId=null;
    alertEl('personalAlertForm').reset();
    alertEl('alertFormTitle').textContent='Create an alert';
    alertEl('cancelPersonalEdit').hidden=true;
    renderPersonalParams();
}
function renderPersonalRules() {
    const target=alertEl('personalRules');target.replaceChildren();
    if (!personalAlerts.rules.length) {target.innerHTML='<p class="form-help">No alerts yet. Create one to get started.</p>';return;}
    for (const rule of personalAlerts.rules) {
        const item=document.createElement('article');item.className='personal-rule';
        const definition=personalAlerts.definitions[rule.alert_key];
        item.innerHTML=`<h3>${alertEscape(rule.name)}</h3><p>${alertEscape(definition?.label || rule.alert_key)} · ${rule.enabled?'Enabled':'Paused'} · ${[rule.send_push?'Push':'',rule.send_email?'Email':''].filter(Boolean).join(' + ')}</p>`;
        const actions=document.createElement('div');actions.className='rule-actions';
        const edit=document.createElement('button');edit.type='button';edit.className='btn btn-secondary';edit.textContent='Edit';edit.setAttribute('aria-label','Edit '+rule.name);
        edit.onclick=()=>{
            personalAlerts.editingId=rule.id;alertEl('ruleName').value=rule.name;alertEl('ruleType').value=rule.alert_key;
            alertEl('rulePush').checked=rule.send_push;alertEl('ruleEmail').checked=rule.send_email;
            alertEl('ruleEnabled').checked=rule.enabled;alertEl('cancelPersonalEdit').hidden=false;
            alertEl('alertFormTitle').textContent='Edit your alert';renderPersonalParams(rule.params);alertEl('ruleName').focus();
        };
        const remove=document.createElement('button');remove.type='button';remove.className='btn btn-secondary';remove.textContent='Delete';remove.setAttribute('aria-label','Delete '+rule.name);
        remove.onclick=async()=>{
            if (!confirm('Delete this alert?')) return;
            remove.disabled=true;
            try {await personalApi(personalRulePath(rule.id),{method:'DELETE'});await loadPersonalRules();alertStatus('Alert deleted.');}
            catch(error){alertStatus(error.message,true);remove.disabled=false;}
        };
        actions.append(edit,remove);item.append(actions);target.append(item);
    }
}
async function loadPersonalRules() {
    const ticket=++personalAlerts.loading;
    personalAlerts.deviceId=Number(alertEl('alertDevice').value) || null;
    personalAlerts.rules=[];alertEl('ruleFields').disabled=true;
    alertEl('personalRules').textContent=personalAlerts.deviceId?'Loading your alerts…':'No trackers are assigned to your account.';
    if (!personalAlerts.deviceId) return;
    try {
        const data=await personalApi(personalRulePath());
        if (ticket!==personalAlerts.loading) return;
        personalAlerts.rules=data.rules;personalAlerts.geofences=data.geofences;
        resetPersonalForm();renderPersonalRules();alertEl('ruleFields').disabled=false;
    } catch(error){if(ticket===personalAlerts.loading)alertStatus(error.message,true);}
}
async function savePersonalRule(event) {
    event.preventDefault();
    if (!alertEl('rulePush').checked && !alertEl('ruleEmail').checked) {alertStatus('Choose Email, Push, or both.',true);return;}
    const body={name:alertEl('ruleName').value,alert_key:alertEl('ruleType').value,params:readPersonalParams(),send_push:alertEl('rulePush').checked,send_email:alertEl('ruleEmail').checked,enabled:alertEl('ruleEnabled').checked};
    alertEl('ruleFields').disabled=true;alertEl('alertDevice').disabled=true;
    try {await personalApi(personalRulePath(personalAlerts.editingId),{method:personalAlerts.editingId==null?'POST':'PUT',body:JSON.stringify(body)});await loadPersonalRules();alertStatus('Your alert is saved.');}
    catch(error){alertStatus(error.message,true);alertEl('ruleFields').disabled=false;}
    finally{alertEl('alertDevice').disabled=false;}
}
document.addEventListener('DOMContentLoaded',async()=>{
    registerServiceWorker();
    alertEl('personalAlertForm').addEventListener('submit',savePersonalRule);
    alertEl('alertDevice').addEventListener('change',loadPersonalRules);
    alertEl('ruleType').addEventListener('change',()=>renderPersonalParams());
    alertEl('cancelPersonalEdit').addEventListener('click',resetPersonalForm);
    alertEl('enableBrowserPush').addEventListener('click',async()=>{
        try {const ok=await enablePushNotifications();alertStatus(ok?'Browser push is enabled on this browser.':'Allow notifications for this site in your browser settings.',!ok);}
        catch(error){alertStatus('Could not enable browser push. Please try again.',true);}
    });
    try {
        const data=await personalApi('my-devices');personalAlerts.definitions=data.types;
        alertEl('alertDevice').replaceChildren(...data.devices.map(d=>new Option(`${d.name} (${d.imei})`,d.id)));
        alertEl('ruleType').replaceChildren(...Object.entries(data.types).map(([key,d])=>new Option(d.label,key)));
        personalAlerts.emailEnabled=data.email_enabled && !!data.email;
        alertEl('ruleEmail').disabled=!personalAlerts.emailEnabled;
        alertEl('deliveryHelp').textContent=data.email_enabled ? data.email ? `Email alerts go to ${data.email}. Allow push on each browser you use.` : 'Add an email address in User Settings to receive email alerts.' : 'Email delivery is not available yet. Browser push is available.';
        alertEl('alertDevice').disabled=!data.devices.length;
        await loadPersonalRules();
    } catch(error){alertStatus(error.message,true);}
});
