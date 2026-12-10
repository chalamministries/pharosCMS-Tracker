"""Personal alert ownership, validation, and isolated trigger state."""
import math
import logging

from fastapi import HTTPException
from sqlalchemy import and_, exists, or_, select

from alerts import ALERT_DEFINITIONS, ALERT_REGISTRY
from core.spatial import point_in_geometry
from models.models import Device, Geofence, User, UserAlertRule, user_device_association

logger = logging.getLogger(__name__)

PERSONAL_ALERT_TYPES = ('geofence_alert', 'low_battery', 'offline_detection',
                        'speed_tolerance', 'idle_timeout_minutes', 'towing_threshold_meters')


def device_access(user_id, is_admin, is_company_admin, company_id):
    return or_(is_admin, and_(is_company_admin, company_id.is_not(None), company_id == Device.company_id),
               exists(select(1).where(user_device_association.c.user_id == user_id,
                                      user_device_association.c.device_id == Device.id)))


async def available_geofences(session, user):
    query = select(Geofence).where(Geofence.is_active.is_(True))
    if not user.is_admin:
        query = query.where(Geofence.user_id == user.id)
    return (await session.execute(query)).scalars().all()


def validate_params(key, values):
    if key not in PERSONAL_ALERT_TYPES:
        raise HTTPException(422, 'Unsupported personal alert type.')
    definition = ALERT_DEFINITIONS[key]
    fields = {f.key: f for f in definition.fields}
    if set(values) - set(fields):
        raise HTTPException(422, 'Unknown alert parameters.')
    params = definition.default_params() | values
    for name, f in fields.items():
        condition = f.show_if
        if condition:
            allowed = condition.get('values', [condition.get('value')])
            if str(params.get(condition['key'])) not in [str(v) for v in allowed]:
                continue
        value = params.get(name)
        if value is None or value == '':
            if f.required:
                raise HTTPException(422, f'{f.label} is required.')
            continue
        valid = True
        if f.field_type == 'number':
            valid = (isinstance(value, (int, float)) and not isinstance(value, bool)
                     and math.isfinite(value) and f.min_value <= value <= f.max_value)
        elif f.field_type == 'checkbox':
            valid = isinstance(value, bool)
        elif f.options:
            valid = value in [o['value'] for o in f.options]
        elif name == 'geofence_id':
            valid = isinstance(value, int) and not isinstance(value, bool) and value > 0
        else:
            valid = isinstance(value, str) and len(value) <= 120
        if not valid:
            raise HTTPException(422, f'Invalid value for {f.label}.')
    return params


class RuleState:
    def __init__(self, state, values):
        self.base = state
        self.alert_states = values

    def __getattr__(self, key):
        return getattr(self.base, key)


async def evaluate_personal_alerts(db, device, state, position=None):
    """Only evaluate rules whose owner can still access this tracker."""
    async with db.get_session() as session:
        rows = (await session.execute(select(UserAlertRule, User).join(User, User.id == UserAlertRule.user_id)
            .join(Device, Device.id == UserAlertRule.device_id)
            .where(Device.id == device.id, UserAlertRule.enabled.is_(True),
                   device_access(User.id, User.is_admin, User.is_company_admin, User.company_id)))).all()
        state.alert_states = state.alert_states or {}
        values = state.alert_states.setdefault('personal_alerts', {})
        active = {str(rule.id) for rule, _ in rows}
        for key in list(values):
            if key not in active:
                del values[key]
        results = []
        for rule, owner in rows:
            try:
                module = ALERT_REGISTRY.get(rule.alert_key)
                if rule.alert_key not in PERSONAL_ALERT_TYPES or not module:
                    continue
                periodic = hasattr(module, 'check_device')
                if periodic != (position is None):
                    continue
                version = rule.updated_at.isoformat()
                entry = values.setdefault(str(rule.id), {})
                if entry.get('version') != version:
                    entry.clear()
                    entry.update(version=version, state={})
                scoped = RuleState(state, entry['state'])
                if rule.alert_key == 'geofence_alert':
                    fences = await available_geofences(session, owner)
                    fence = next((g for g in fences if g.id == rule.params.get('geofence_id')), None)
                    if not fence:
                        continue
                    inside = point_in_geometry(position.latitude, position.longitude, fence.polygon_wkt, fence.buffer_meters or 50)
                    previous = scoped.alert_states.get('inside')
                    scoped.alert_states['inside'] = inside
                    event = 'enter' if inside else 'exit'
                    if previous is None or previous == inside or rule.params.get('event_type', 'both') not in ('both', event):
                        continue
                    found = [{'type': 'geofence_' + event, 'severity': 'warning',
                              'message': f'Geofence {"Entered" if inside else "Exited"}: {fence.name}',
                              'alert_metadata': {'geofence_id': fence.id, 'geofence_name': fence.name, 'event': event}}]
                elif periodic:
                    result = await module().check_device(device, scoped, rule.params)
                    found = [result] if result else []
                else:
                    found = await module().check_many(position, device, scoped, rule.params)
                for result in found:
                    result.update(notify_user_ids=[rule.user_id], send_push=rule.send_push,
                                  send_email=rule.send_email, send_voip=False, channels=[], personal_alert=True)
                    result.setdefault('alert_metadata', {}).update(rule_name=rule.name, personal_rule_id=rule.id)
                    result.setdefault('latitude', position.latitude if position else state.last_latitude)
                    result.setdefault('longitude', position.longitude if position else state.last_longitude)
                    results.append(result)
            except Exception:
                logger.exception('Personal alert evaluation failed for rule %s', rule.id)
        return results
