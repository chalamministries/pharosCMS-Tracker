"""Self-service alerts for trackers accessible to the signed-in user."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import func, select

from alerts import ALERT_DEFINITIONS_PUBLIC
from core.auth import get_current_user, verify_device_access
from core.audit import write_audit_log
from core.config import get_settings
from core.database import get_db
from core.personal_alerts import PERSONAL_ALERT_TYPES, available_geofences, device_access, validate_params
from models.models import Device, User, UserAlertRule

router = APIRouter(prefix='/api/alerts', tags=['personal-alerts'])


class PersonalRuleIn(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    alert_key: str
    params: dict = Field(default_factory=dict)
    send_push: StrictBool = True
    send_email: StrictBool = False
    enabled: StrictBool = True


def rule_json(rule):
    return {key: getattr(rule, key) for key in ('id', 'name', 'alert_key', 'params', 'send_push', 'send_email', 'enabled')}


@router.get('/my-devices')
async def my_alert_devices(user=Depends(get_current_user)):
    async with get_db().get_session() as session:
        query = select(Device).join(User, User.id == user.id).where(
            Device.is_active.is_(True),
            device_access(User.id, User.is_admin, User.is_company_admin, User.company_id))
        devices = (await session.execute(query.order_by(Device.name))).scalars().all()
    definitions = {}
    for key in PERSONAL_ALERT_TYPES:
        d = ALERT_DEFINITIONS_PUBLIC[key]
        definitions[key] = {'label': d.label, 'description': d.description,
            'fields': [vars(f) for f in d.fields]}
    return {'devices': [{'id': d.id, 'name': d.name, 'imei': d.imei} for d in devices],
            'types': definitions, 'email_enabled': bool(get_settings().smtp_enabled), 'email': user.email}


@router.get('/devices/{device_id}/my-rules')
async def my_alert_rules(device_id: int, user=Depends(verify_device_access)):
    async with get_db().get_session() as session:
        rows = (await session.execute(select(UserAlertRule).where(
            UserAlertRule.device_id == device_id, UserAlertRule.user_id == user.id).order_by(UserAlertRule.id))).scalars().all()
        geofences = await available_geofences(session, user)
        return {'rules': [rule_json(r) for r in rows],
                'geofences': [{'id': g.id, 'name': g.name} for g in geofences]}


async def save_rule(device_id, payload, user, rule_id=None):
    if not payload.send_push and not payload.send_email:
        raise HTTPException(422, 'Choose Email, Push, or both.')
    if payload.send_email and (not get_settings().smtp_enabled or not user.email):
        raise HTTPException(422, 'Email delivery requires configured email and an address in your profile.')
    params = validate_params(payload.alert_key, payload.params)
    async with get_db().get_session() as session:
        device = (await session.execute(select(Device).where(Device.id == device_id).with_for_update())).scalar_one_or_none()
        if not device:
            raise HTTPException(404, 'Tracker not found.')
        if payload.alert_key == 'geofence_alert':
            fences = await available_geofences(session, user)
            if params['geofence_id'] not in {g.id for g in fences}:
                raise HTTPException(422, 'Choose a geofence available to you for this tracker.')
        if rule_id is None:
            count = await session.scalar(select(func.count()).select_from(UserAlertRule).where(
                UserAlertRule.device_id == device_id, UserAlertRule.user_id == user.id))
            if count >= 25:
                raise HTTPException(422, 'Limit of 25 personal alerts per tracker reached.')
            rule = UserAlertRule(user_id=user.id, device_id=device_id)
            session.add(rule)
        else:
            rule = await session.get(UserAlertRule, rule_id)
            if not rule or rule.user_id != user.id or rule.device_id != device_id:
                raise HTTPException(404, 'Alert rule not found.')
        for key, value in payload.model_dump().items():
            setattr(rule, key, params if key == 'params' else value)
        rule.updated_at = datetime.utcnow()
        await session.flush()
        return rule_json(rule)


@router.post('/devices/{device_id}/my-rules')
async def create_my_rule(device_id: int, payload: PersonalRuleIn, request: Request, user=Depends(verify_device_access)):
    rule = await save_rule(device_id, payload, user)
    await write_audit_log('personal_alert.created', actor=user, target_type='personal_alert', target_id=rule['id'], request=request)
    return rule


@router.put('/devices/{device_id}/my-rules/{rule_id}')
async def update_my_rule(device_id: int, rule_id: int, payload: PersonalRuleIn, request: Request, user=Depends(verify_device_access)):
    rule = await save_rule(device_id, payload, user, rule_id)
    await write_audit_log('personal_alert.updated', actor=user, target_type='personal_alert', target_id=rule['id'], request=request)
    return rule


@router.delete('/devices/{device_id}/my-rules/{rule_id}')
async def delete_my_rule(device_id: int, rule_id: int, request: Request, user=Depends(verify_device_access)):
    async with get_db().get_session() as session:
        rule = await session.get(UserAlertRule, rule_id)
        if not rule or rule.user_id != user.id or rule.device_id != device_id:
            raise HTTPException(404, 'Alert rule not found.')
        await session.delete(rule)
    await write_audit_log('personal_alert.deleted', actor=user, target_type='personal_alert', target_id=rule_id, request=request)
    return {'success': True}
