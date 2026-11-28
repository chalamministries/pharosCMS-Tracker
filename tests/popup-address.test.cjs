const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function popup(fetch) {
    const element = {dataset:{locationKey:'38.00000,-9.00000'},innerHTML:''};
    const escape = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    const context = {window:{},document:{getElementById:()=>element},_esc:escape,API_BASE:'/api',apiFetch:fetch,MAP_TILES:{},populateMapPicker(){},applyTileLayer(){}};
    vm.createContext(context);
    const source = fs.readFileSync(path.join(__dirname,'../web/js/dashboard-map.js'),'utf8');
    vm.runInContext(source.slice(source.indexOf('const _popupSensorsExpanded'),source.indexOf('function togglePopupSensors(')),context);
    const ensureMapbox=context.ensureAddressMapboxLayer;
    context.ensureAddressMapboxLayer=async()=>vm.runInContext('_popupMapboxActive=true',context);
    return {context,element,ensureMapbox};
}

test('lookup is click-only, sends popup coordinates, and caches a successful address',async()=>{
    let calls=0;
    const {context:c,element:e}=popup(async(url,options)=>{
        calls++;assert.equal(url,'/api/devices/1/address');assert.equal(options.method,'POST');
        assert.deepEqual(JSON.parse(options.body),{latitude:38,longitude:-9});
        return {ok:true,json:async()=>({address:'Example Road',attribution:'Example provider'})};
    });
    assert.match(c.popupAddressHtml(1,38,-9),/event\.stopPropagation\(\)/);assert.equal(calls,0);
    await c.showTrackerAddress(1,38,-9);assert.match(e.innerHTML,/Example Road/);
    await c.showTrackerAddress(1,38,-9);assert.equal(calls,1);
    assert.match(c.popupAddressHtml(1,38.01,-9),/Show address/);
});

test('duplicate clicks share one request and loading survives popup redraw',async()=>{
    let finish,calls=0;
    const {context:c}=popup(()=>{calls++;return new Promise(resolve=>finish=resolve)});
    const request=c.showTrackerAddress(1,38,-9);
    assert.match(c.popupAddressHtml(1,38,-9),/Looking up address/);
    await c.showTrackerAddress(1,38,-9);assert.equal(calls,1);
    finish({ok:true,json:async()=>({address:'Example'})});await request;
});

test('an older request never writes an address onto a newer tracker position',async()=>{
    let finish;
    const {context:c,element:e}=popup(()=>new Promise(resolve=>finish=resolve));
    const request=c.showTrackerAddress(1,38,-9);
    await new Promise(setImmediate);
    e.dataset.locationKey='38.01000,-9.00000';e.innerHTML='New position';
    finish({ok:true,json:async()=>({address:'Old position address'})});await request;
    assert.equal(e.innerHTML,'New position');
});

test('failures offer an explicit retry and returned text is escaped',async()=>{
    let calls=0;
    const {context:c,element:e}=popup(async()=>{
        calls++;
        return calls===1?{ok:false,json:async()=>({detail:'Provider unavailable'})}
            :{ok:true,json:async()=>({address:'<img src=x onerror=alert(1)>',attribution:'<script>x</script>'})};
    });
    await c.showTrackerAddress(1,38,-9);assert.match(e.innerHTML,/Try again/);assert.match(e.innerHTML,/Provider unavailable/);
    await c.showTrackerAddress(1,38,-9);
    assert.equal(calls,2);assert.ok(!e.innerHTML.includes('<img'));assert.ok(!e.innerHTML.includes('<script>'));
});

test('Mapbox configuration selects an attributed Mapbox layer before geocoding',async()=>{
    let selected,calls=0;
    const {context:c,ensureMapbox}=popup(async url=>{
        calls++;assert.equal(url,'/api/geocoding/mapbox');
        return {ok:true,json:async()=>({public_token:'pk.test.stub'})};
    });
    c.applyTileLayer=key=>{selected=key;vm.runInContext('_popupMapboxActive=true',c)};
    await ensureMapbox();
    assert.equal(selected,'mapbox_dark');assert.equal(calls,1);
    assert.match(c.MAP_TILES.mapbox_dark.url,/api\.mapbox\.com\/styles\/v1\/mapbox\/dark-v11\/tiles\/256/);
    assert.match(c.MAP_TILES.mapbox_dark.attribution,/Mapbox/);
    await ensureMapbox();assert.equal(calls,1);
});

test('temporary addresses are discarded when a popup closes',async()=>{
    const {context:c}=popup(async()=>({ok:true,json:async()=>({address:'Temporary address',cacheable:false})}));
    await c.showTrackerAddress(1,38,-9);assert.match(c.popupAddressHtml(1,38,-9),/Temporary address/);
    c.clearPopupAddress(1);assert.match(c.popupAddressHtml(1,38,-9),/Show address/);
});
