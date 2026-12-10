"""Ownership and delivery isolation for self-service alerts; no notifications sent."""
import asyncio
from datetime import datetime, timedelta
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
import tempfile
from unittest.mock import patch, AsyncMock

os.environ.setdefault('DATABASE_URL', 'sqlite+aiosqlite:///:memory:')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import httpx
from fastapi import FastAPI, HTTPException
from sqlalchemy import delete, select, update
from core.database import DatabaseService
from core.auth import get_current_user, require_permission
from core.personal_alerts import evaluate_personal_alerts
from models.models import Base, Company, Device, User, UserAlertRule, Geofence, user_device_association
with patch('pkgutil.iter_modules', return_value=[]):
    from routes.personal_alerts import router


class PersonalAlertTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.db=DatabaseService('sqlite+aiosqlite:///'+self.temp.name+'/test.db')
        async with self.db.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with self.db.get_session() as session:
            session.add_all([Company(id=1,name='One'),Company(id=2,name='Two')])
            await session.flush()
            self.users=[User(id=i,username='user'+str(i),email='user'+str(i)+'@example.test',password_hash='unused',company_id=1 if i<12 else 2,permissions=[],is_admin=False,is_company_admin=False) for i in (10,11,12)]
            session.add_all(self.users)
            session.add_all([Device(id=1,imei='1111111111',name='Assigned',protocol='h02',company_id=1,config={}),Device(id=2,imei='2222222222',name='Other',protocol='h02',company_id=2,config={})])
            await session.flush()
            await session.execute(user_device_association.insert(),[{'user_id':10,'device_id':1},{'user_id':11,'device_id':1}])
            session.add_all([Geofence(id=1,user_id=10,device_id=1,name='My tracker zone',polygon_wkt='POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))',alert_on_enter=False,alert_on_exit=False,buffer_meters=0),Geofence(id=2,user_id=12,device_id=2,name='Private zone',polygon_wkt='POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))')])
        async with self.db.get_session() as session:
            session.add_all([
                Geofence(id=3,user_id=11,device_id=1,name='Other user shared tracker zone',polygon_wkt='POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))'),
                Geofence(id=4,user_id=11,device_id=None,name='Other user global zone',polygon_wkt='POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))'),
                Geofence(id=5,user_id=10,device_id=None,name='My global zone',polygon_wkt='POLYGON ((0 0, 1 0, 1 1, 0 1, 0 0))'),
            ])
        self.caller=self.users[0]
        self.app=FastAPI();self.app.include_router(router)
        self.app.dependency_overrides[get_current_user]=lambda:self.caller
        for target in ('routes.personal_alerts.get_db','core.auth.get_db'):
            p=patch(target,return_value=self.db);p.start();self.addCleanup(p.stop)
        p=patch('routes.personal_alerts.get_settings',return_value=SimpleNamespace(smtp_enabled=True));p.start();self.addCleanup(p.stop)
        p=patch('routes.personal_alerts.write_audit_log',new=lambda *a,**k:asyncio.sleep(0));p.start();self.addCleanup(p.stop)
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app),base_url='http://test')
        self.path='/api/alerts/devices/1/my-rules'
        self.payload={'name':'My offline alert','alert_key':'offline_detection','params':{'timeout_hours':1},'send_push':True,'send_email':True}

    async def asyncTearDown(self):
        await self.client.aclose();await self.db.engine.dispose();self.temp.cleanup()

    async def create(self,**changes):
        r=await self.client.post(self.path,json=self.payload|changes)
        self.assertEqual(r.status_code,200,r.text)
        return r.json()

    async def test_zero_permission_user_can_crud_only_their_own_rules(self):
        listed=await self.client.get('/api/alerts/my-devices')
        self.assertEqual([d['id'] for d in listed.json()['devices']],[1])
        own=await self.create()
        self.caller=self.users[1];other=await self.create(name='Another user')
        visible=(await self.client.get(self.path)).json()['rules']
        self.assertEqual([r['id'] for r in visible],[other['id']])
        for method in ('put','delete'):
            kwargs={'json':self.payload} if method=='put' else {}
            r=await getattr(self.client,method)(self.path+'/'+str(own['id']),**kwargs)
            self.assertEqual(r.status_code,404)
        self.caller=self.users[0]
        r=await self.client.put(self.path+'/'+str(own['id']),json=self.payload|{'enabled':False,'name':'Updated'})
        self.assertEqual(r.status_code,200,r.text)
        self.assertFalse(r.json()['enabled'])
        self.assertEqual((await self.client.delete(self.path+'/'+str(own['id']))).status_code,200)
        self.caller=self.users[1]
        self.assertEqual(len((await self.client.get(self.path)).json()['rules']),1)
        async with self.db.get_session() as s:
            device=await s.get(Device,1);self.assertEqual(device.config,{})
        with self.assertRaises(HTTPException) as denied:
            await require_permission('edit_devices')(self.users[0])
        self.assertEqual(denied.exception.status_code,403)

    async def test_unassigned_device_is_denied_and_authentication_required(self):
        for method in ('get','post'):
            kwargs={'json':self.payload} if method=='post' else {}
            self.assertEqual((await getattr(self.client,method)('/api/alerts/devices/2/my-rules',**kwargs)).status_code,403)
        self.app.dependency_overrides.clear()
        self.assertEqual((await self.client.get('/api/alerts/my-devices')).status_code,401)

    async def test_rejects_recipient_owner_command_and_extra_channel_injection(self):
        for injected in ({'user_id':11},{'notify_user_ids':[11]},{'channels':['secret']},{'send_voip':True},{'action_command':'engineStop'}):
            self.assertEqual((await self.client.post(self.path,json=self.payload|injected)).status_code,422)
        for changes in ({'send_push':False,'send_email':False},{'params':{'timeout_hours':0}},{'params':{'timeout_hours':'NaN'}},{'params':{'timeout_hours':1,'action_command':'engineStop'}},{'alert_key':'__custom__'}):
            self.assertEqual((await self.client.post(self.path,json=self.payload|changes)).status_code,422)

    async def test_geofence_access_and_all_crossing_directions(self):
        for event in ('enter','exit','both'):
            rule=await self.create(alert_key='geofence_alert',params={'geofence_id':1,'event_type':event})
            state=SimpleNamespace(alert_states={},last_latitude=0,last_longitude=0)
            device=SimpleNamespace(id=1)
            async def at(x):return await evaluate_personal_alerts(self.db,device,state,SimpleNamespace(latitude=x,longitude=x))
            self.assertEqual(await at(2),[])
            enter=await at(.5)
            self.assertEqual([r['type'] for r in enter],['geofence_enter'] if event in ('enter','both') else [])
            self.assertEqual(await at(.5),[])
            exit=await at(2)
            self.assertEqual([r['type'] for r in exit],['geofence_exit'] if event in ('exit','both') else [])
            await self.client.delete(self.path+'/'+str(rule['id']))
        bad=self.payload|{'alert_key':'geofence_alert','params':{'geofence_id':2,'event_type':'enter'}}
        self.assertEqual((await self.client.post(self.path,json=bad)).status_code,422)

    async def test_geofence_choices_and_saves_are_owner_only_even_on_shared_tracker(self):
        for company_admin in (False, True):
            self.caller.is_company_admin=company_admin
            data=(await self.client.get(self.path)).json()
            self.assertEqual({g['id'] for g in data['geofences']},{1,5})
            for foreign_id in (2,3,4):
                payload=self.payload|{'alert_key':'geofence_alert','params':{'geofence_id':foreign_id,'event_type':'both'}}
                self.assertEqual((await self.client.post(self.path,json=payload)).status_code,422)
        self.caller.is_company_admin=False
        own=await self.create(alert_key='geofence_alert',params={'geofence_id':1,'event_type':'both'})
        payload=self.payload|{'alert_key':'geofence_alert','params':{'geofence_id':3,'event_type':'both'}}
        self.assertEqual((await self.client.put(self.path+'/'+str(own['id']),json=payload)).status_code,422)

    async def test_admin_can_choose_all_users_geofences(self):
        self.caller.is_admin=True
        async with self.db.get_session() as s:
            await s.execute(update(User).where(User.id==self.caller.id).values(is_admin=True))
        data=(await self.client.get(self.path)).json()
        self.assertEqual({g['id'] for g in data['geofences']},{1,2,3,4,5})
        await self.create(alert_key='geofence_alert',params={'geofence_id':2,'event_type':'both'})
        state=SimpleNamespace(alert_states={},last_latitude=0,last_longitude=0)
        await evaluate_personal_alerts(self.db,SimpleNamespace(id=1),state,SimpleNamespace(latitude=2,longitude=2))
        results=await evaluate_personal_alerts(self.db,SimpleNamespace(id=1),state,SimpleNamespace(latitude=.5,longitude=.5))
        self.assertEqual([r['type'] for r in results],['geofence_enter'])

    async def test_existing_rule_stops_when_geofence_is_no_longer_owned(self):
        await self.create(alert_key='geofence_alert',params={'geofence_id':1,'event_type':'both'})
        state=SimpleNamespace(alert_states={},last_latitude=0,last_longitude=0)
        await evaluate_personal_alerts(self.db,SimpleNamespace(id=1),state,SimpleNamespace(latitude=2,longitude=2))
        async with self.db.get_session() as s:
            await s.execute(update(Geofence).where(Geofence.id==1).values(user_id=11))
        results=await evaluate_personal_alerts(self.db,SimpleNamespace(id=1),state,SimpleNamespace(latitude=.5,longitude=.5))
        self.assertEqual(results,[])
        self.assertEqual({g['id'] for g in (await self.client.get(self.path)).json()['geofences']},{5})

    async def test_same_condition_fires_independently_and_resets_for_each_user(self):
        await self.create()
        self.caller=self.users[1];await self.create()
        state=SimpleNamespace(alert_states={},last_update=datetime.utcnow()-timedelta(hours=3),last_latitude=0,last_longitude=0)
        device=SimpleNamespace(id=1)
        results=await evaluate_personal_alerts(self.db,device,state)
        self.assertEqual([r['notify_user_ids'] for r in results],[[10],[11]])
        self.assertTrue(all(r['send_email'] and r['send_push'] and not r['send_voip'] and r['channels']==[] for r in results))
        self.assertEqual(await evaluate_personal_alerts(self.db,device,state),[])
        state.last_update=datetime.utcnow();self.assertEqual(await evaluate_personal_alerts(self.db,device,state),[])
        state.last_update-=timedelta(hours=3)
        self.assertEqual(len(await evaluate_personal_alerts(self.db,device,state)),2)

    async def test_revoked_access_stops_delivery_and_prunes_state(self):
        await self.create()
        state=SimpleNamespace(alert_states={},last_update=datetime.utcnow()-timedelta(hours=3),last_latitude=0,last_longitude=0)
        self.assertEqual(len(await evaluate_personal_alerts(self.db,SimpleNamespace(id=1),state)),1)
        async with self.db.get_session() as s:
            await s.execute(delete(user_device_association).where(user_device_association.c.user_id==10))
        self.assertEqual(await evaluate_personal_alerts(self.db,SimpleNamespace(id=1),state),[])
        self.assertEqual(state.alert_states['personal_alerts'],{})
        self.assertEqual((await self.client.get(self.path)).status_code,403)

    async def test_position_engine_dispatches_to_owner_and_preserves_shared_state(self):
        from core.alert_engine import AlertEngine
        await self.create(alert_key='geofence_alert',params={'geofence_id':1,'event_type':'both'})
        engine=AlertEngine();engine._dispatch_alert=AsyncMock()
        device=SimpleNamespace(id=1,config={'alert_rows':[]},users=[])
        state=SimpleNamespace(alert_states={'legacy_state':True},last_latitude=0,last_longitude=0)
        with patch('core.alert_engine.get_db',return_value=self.db):
            await engine.process_position_alerts(SimpleNamespace(latitude=2,longitude=2),device,state)
            engine._dispatch_alert.assert_not_awaited()
            await engine.process_position_alerts(SimpleNamespace(latitude=.5,longitude=.5),device,state)
        engine._dispatch_alert.assert_awaited_once()
        self.assertEqual(engine._dispatch_alert.call_args.args[2]['notify_user_ids'],[10])
        self.assertTrue(state.alert_states['legacy_state'])
        engine.executor.shutdown(wait=False)

    async def test_email_availability_is_checked(self):
        with patch('routes.personal_alerts.get_settings',return_value=SimpleNamespace(smtp_enabled=False)):
            self.assertEqual((await self.client.post(self.path,json=self.payload)).status_code,422)
            await self.create(send_email=False)


if __name__=='__main__':unittest.main()
