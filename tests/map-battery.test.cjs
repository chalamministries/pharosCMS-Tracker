const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const context = {window:{},document:{createElement:()=>({})}};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/js/device-sensor-display.js'),'utf8'),context);
const display = context.window.DeviceSensorDisplay;
const device = key => ({id:4,config:{sensors:key?{battery_level:key}:{}}});

test('chosen source shows Battery percentage and hides only the duplicate raw row',()=>{
    const sensors={h02_io1:'310',h02_io8:'97',flags_raw:'FFFFFBFF'};
    const rows=display.rows(device('h02_io8'),sensors);
    assert.equal(rows.find(r=>r.label==='Battery').display,'97%');
    assert.equal(rows.filter(r=>r.key==='h02_io8').length,1);
    assert.ok(rows.some(r=>r.key==='h02_io1'));
    assert.deepEqual(sensors,{h02_io1:'310',h02_io8:'97',flags_raw:'FFFFFBFF'});
});
test('mapping belongs to one device, with no assumed firmware-wide source',()=>{
    assert.equal(display.rows(device(''),{h02_io8:'97'})[0].label,'H02 Io8');
    assert.equal(display.rows(device('other'),{h02_io8:'97',other:42}).find(r=>r.label==='Battery').display,'42%');
});
test('zero and full charge are real percentages',()=>{
    for(const value of [0,'0',100,'100',' 97.5 ']){
        assert.equal(display.rows(device('io'),{io:value}).find(r=>r.label==='Battery').display,`${Number(value)}%`);
    }
});
test('missing or invalid values are unavailable, never fake zero or clamped percent',()=>{
    for(const value of [null,undefined,'',false,true,'not a number',-1,101,Infinity,'0x40',{},[]]){
        assert.equal(display.rows(device('io'),{io:value}).find(r=>r.label==='Battery').display,'Unavailable');
    }
    assert.equal(display.rows(device('io'),{}).find(r=>r.label==='Battery').display,'Unavailable');
});
test('saving or clearing source preserves other mappings and device settings',()=>{
    const config={sensors:{temperature:'temp'},alert_rows:[{id:1}],offline_timeout_hours:24};
    const mapped=display.settings(config,'h02_io8');
    assert.equal(mapped.sensors.battery_level,'h02_io8');
    assert.equal(mapped.sensors.temperature,'temp');
    assert.equal(mapped.alert_rows,config.alert_rows);
    assert.equal(config.sensors.battery_level,undefined);
    const cleared=display.settings(mapped,'');
    assert.equal(cleared.sensors.battery_level,undefined);
    assert.equal(cleared.sensors.temperature,'temp');
});
test('dropdown retains saved source during a temporary absence of telemetry',()=>{
    const select={options:[],replaceChildren(){this.options=[]},appendChild(x){this.options.push(x)}};
    display.populate(select,{...device('h02_io8'),state:{sensors:{other:'2'}}});
    assert.equal(select.value,'h02_io8');
    assert.ok(select.options.some(x=>x.value==='h02_io8'&&x.textContent.includes('no current reading')));
    display.populate(select,null);
    assert.equal(select.value,'');
    assert.equal(select.options.length,1);
});
test('map history keeps raw source key and rendered values are escaped',()=>{
    const html=display.render(device('h02_io8'),{h02_io8:'100',other:'<img src=x onerror=alert(1)>'},true);
    assert.match(html,/Battery/);assert.match(html,/100%/);
    assert.match(html,/data-sensor-key="h02_io8"/);
    assert.ok(!html.includes('<img'));
    assert.match(html,/&lt;img/);
    const malicious="x'\" onmouseover=alert(1)";
    const escaped=display.render(device(malicious),{[malicious]:80},true);
    assert.ok(!escaped.includes('data-sensor-key="'+malicious+'"'));
    assert.match(escaped,/&#39;&quot;/);
});
test('read-only viewer sees value without edit or history actions',()=>{
    const html=display.render(device('h02_io8'),{h02_io8:73},false);
    assert.match(html,/73%/);assert.ok(!html.includes('onclick='));
});
test('custom labels are per-device and do not rename raw history keys',()=>{
    const d={id:4,config:{sensors:{battery_level:'h02_io8'},sensor_labels:{h02_io1:'Network country',h02_io8:'Internal battery'}}};
    const rows=display.rows(d,{h02_io1:310,h02_io8:100});
    assert.equal(rows.find(r=>r.key==='h02_io1').label,'Network country');
    assert.equal(rows.find(r=>r.key==='h02_io8').label,'Internal battery');
    assert.equal(rows.find(r=>r.key==='h02_io8').display,'100%');
    assert.equal(display.rows(device(''),{h02_io1:310})[0].label,'H02 Io1');
    const html=display.render({...d,config:{...d.config,sensor_labels:{h02_io8:'<svg onload=alert(1)>'}}},{h02_io8:100},true);
    assert.ok(!html.includes('<svg'));
    assert.match(html,/data-sensor-key="h02_io8"/);
});
test('left tile displays chosen percentage, including zero, and never converts volts to percent',()=>{
    const d={...device('h02_io8'),sensors:{h02_io8:'100'}};
    assert.match(display.batteryCard(d),/100%/);
    d.sensors.h02_io8='0';assert.match(display.batteryCard(d),/0%/);
    assert.match(display.batteryCard({...device(''),sensors:{battery_voltage:3.7}}),/Unavailable/);
    assert.match(display.batteryCard({...device(''),sensors:{battery_pct:61}}),/61%/);
});
test('native decoded battery percentage appears automatically on map and tile',()=>{
    const d={...device(''),sensors:{battery_level:100,battery_voltage:4.1,h02_io8:'100'}};
    const rows=display.rows(d,d.sensors);
    assert.equal(rows.find(r=>r.key==='battery_level').label,'Battery');
    assert.equal(rows.find(r=>r.key==='battery_level').display,'100%');
    assert.match(display.batteryCard(d),/100%/);
});
test('actual sidebar renderer updates the same battery row after new telemetry',()=>{
    const sidebar=fs.readFileSync(path.join(__dirname,'../web/js/dashboard-devices.js'),'utf8');
    context.getVehicleStatus=()=>({cls:'idle',label:'IDLING'});
    context.timeAgo=()=> 'Just now';context.formatDateToLocal=()=> 'Now';
    context._sidebarMaintenanceHtml=()=>'';context.hasPermission=()=>false;
    context.localStorage={getItem:()=>null};context._esc=s=>String(s);
    context.DeviceSensorDisplay=display;
    vm.runInContext(sidebar.slice(sidebar.indexOf('function getDeviceCardContent('),sidebar.indexOf('function updateSidebarCard(')),context);
    const d={...device('h02_io8'),name:'Demo',imei:'1234567890',sensors:{h02_io8:100}};
    assert.match(context.getDeviceCardContent(d,'🚗'),/100%/);
    d.sensors.h02_io8=42;
    const updated=context.getDeviceCardContent(d,'🚗');
    assert.match(updated,/42%/);assert.ok(!updated.includes('100%'));
});

test('actual map marker renders battery and permission-controlled history without reference errors',()=>{
    const source=fs.readFileSync(path.join(__dirname,'../web/js/dashboard-map.js'),'utf8');
    for(const canHistory of [false,true]) for(const motion of [false,true,'auto']) for(const speed of [0,10]){
        let popup, signal;
        const marker={bindPopup(html){popup=html;return this},on(){return this}};
        const ctx={window:{},DeviceSensorDisplay:display,devices:[{id:4,name:'Demo',protocol:'h02',vehicle_type:'car',custom_attributes:motion===true?{status_display:'motion'}:{},config:{sensors:{battery_level:'h02_io8'}}}],
            VEHICLE_ICONS:{car:{emoji:'🚗'}},markers:{},markerState:{},accuracyCircles:{},
            hasPermission:()=>canHistory,fmtSpeed:String,fmtAlt:String,fmtOdometer:String,
            _makeMarkerIcon:(type,value)=>{signal=value;return null},L:{marker:()=>marker},clusterGroup:{addLayer(){}},
            _updateLiveBreadcrumbTrail(){},refreshClusterIcons(){}};
        vm.createContext(ctx);
        vm.runInContext(source.slice(source.indexOf('const _popupSensorsExpanded'),source.indexOf('/**',source.indexOf('function updateDeviceMarker('))),ctx);
        ctx.updateDeviceMarker(4,{last_latitude:10,last_longitude:20,last_speed:speed,ignition_on:false,sensors:{h02_io8:100,...(motion==='auto'?{h02_message_type:'V1',h02_layout:'sinotrack_v1'}:{})}});
        assert.match(popup,/Battery/);assert.match(popup,/100%/);
        if(motion){
            assert.match(popup,/>Motion</);assert.match(popup,speed>=3?/>Moving</:/>Stopped</);
            assert.ok(!popup.includes('Ignition'));assert.ok(!popup.includes('>OFF<'));
            assert.equal(signal,speed>=3);
        }else{assert.match(popup,/>OFF</);assert.equal(signal,false)}
        assert.equal(popup.includes('openSensorHistoryModal'),canHistory);
        assert.ok(ctx.markers[4]);
    }
});

test('motion mode is per-device and handles threshold and missing GPS speed',()=>{
    const d={custom_attributes:{status_display:'motion'},ignition_on:false};
    for(const speed of [0,2.99,3,40]){
        const m=display.motionStatus(d,{last_speed:speed,ignition_on:true});
        assert.equal(m.label,speed>=3?'Moving':'Stopped');
    }
    for(const speed of [undefined,null,NaN,Infinity,-1,'20']){
        assert.equal(display.motionStatus(d,{last_speed:speed}).label,'Unknown');
    }
    assert.equal(display.motionStatus({ignition_on:false,last_speed:40}),null);
});

test('all recognized SinoTrack V1 devices automatically use motion without an override',()=>{
    const sensors={h02_message_type:'V1',h02_layout:'sinotrack_v1'};
    for(const id of [1,99]){
        const d={id,protocol:'h02',custom_attributes:{},sensors,ignition_on:false,last_speed:40};
        assert.equal(display.motionStatus(d).label,'Moving');
        assert.equal(display.motionStatus(d,{last_speed:0,sensors}).label,'Stopped');
        assert.equal(display.motionStatus({...d,custom_attributes:{status_display:'ignition'}}),null);
        assert.equal(display.motionStatus(d,{last_speed:40,sensors:{h02_message_type:'V1',h02_layout:'legacy_h02'}}),null);
    }
    for(const metadata of [{},{h02_message_type:'V1'},
        {h02_message_type:'V8',h02_layout:'sinotrack_v8'},
        {h02_message_type:'V4',h02_layout:'sinotrack_v1'}]){
        assert.equal(display.motionStatus({protocol:'h02',sensors:metadata,last_speed:40}),null);
    }
});

test('history uses GPS motion for automatic V1 profiles without rewriting raw ignition',()=>{
    const source=fs.readFileSync(path.join(__dirname,'../web/js/dashboard-history.js'),'utf8');
    const start=source.indexOf('function updatePointDetails(');
    const content={innerHTML:''};
    const d={id:1,protocol:'h02',sensors:{h02_message_type:'V1',h02_layout:'sinotrack_v1'}};
    const ctx={DeviceSensorDisplay:display,devices:[d],historyDeviceId:1,document:{getElementById:()=>content},
        getPinnedHistoryAttrs:()=>[],fmtSpeed:String,fmtAlt:String};
    vm.createContext(ctx);vm.runInContext(source.slice(start,source.indexOf('\nfunction ',start+1)),ctx);
    const point={properties:{speed:40,ignition:false,sensors:{}},geometry:{coordinates:[-9,38]}};
    ctx.updatePointDetails(point);
    assert.match(content.innerHTML,/>Motion</);assert.match(content.innerHTML,/>Moving</);
    assert.ok(!content.innerHTML.includes('Ignition'));assert.equal(point.properties.ignition,false);
    d.custom_attributes={status_display:'ignition'};
    ctx.updatePointDetails(point);assert.match(content.innerHTML,/>Ignition</);assert.match(content.innerHTML,/>OFF</);
});

test('sidebar motion overrides ignition but preserves offline and pending states',()=>{
    const source=fs.readFileSync(path.join(__dirname,'../web/js/dashboard-devices.js'),'utf8');
    const ctx={DeviceSensorDisplay:display,Date};vm.createContext(ctx);
    vm.runInContext(source.slice(source.indexOf('function getVehicleStatus('),source.indexOf('function setSortMode(')),ctx);
    const d={id:4,custom_attributes:{status_display:'motion'},last_update:new Date().toISOString(),last_latitude:10,last_speed:40,ignition_on:false};
    assert.equal(ctx.getVehicleStatus(d).label,'Moving');
    assert.equal(ctx.getVehicleStatus({...d,last_speed:0,ignition_on:true}).label,'Stopped');
    assert.equal(ctx.getVehicleStatus({...d,last_speed:null}).label,'Unknown');
    assert.equal(ctx.getVehicleStatus({...d,last_update:'2000-01-01T00:00:00Z'}).label,'Offline');
    assert.equal(ctx.getVehicleStatus({custom_attributes:d.custom_attributes}).label,'Pending');
    assert.equal(ctx.getVehicleStatus({...d,custom_attributes:{}}).label,'Stopped');
    const automatic={...d,protocol:'h02',custom_attributes:{},sensors:{h02_message_type:'V1',h02_layout:'sinotrack_v1'}};
    assert.equal(ctx.getVehicleStatus(automatic).label,'Moving');
    assert.equal(ctx.getVehicleStatus({...automatic,last_update:'2000-01-01T00:00:00Z'}).label,'Offline');
    const renderer={...ctx,timeAgo:()=> 'Now',formatDateToLocal:()=> 'Now',_sidebarMaintenanceHtml:()=>'',
        hasPermission:()=>false,localStorage:{getItem:()=>null},_esc:String};
    vm.createContext(renderer);
    vm.runInContext(source.slice(source.indexOf('function getDeviceCardContent('),source.indexOf('function updateSidebarCard(')),renderer);
    const html=renderer.getDeviceCardContent({...d,name:'Portable',config:{}},'🚗');
    assert.match(html,/>Moving</);assert.ok(!html.includes('ign-badge'));assert.ok(!html.includes('engine running'));
});
