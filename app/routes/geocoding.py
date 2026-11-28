"""Click-only Mapbox address lookup; temporary results are never persisted."""
import asyncio
import json
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from core.auth import get_current_user, verify_device_access, require_permission
from core.config import get_settings

router = APIRouter(prefix='/api', tags=['geocoding'])


class AddressLookup(BaseModel):
    latitude: float = Field(ge=-90, le=90, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)


def _mapbox_token():
    token = (get_settings().mapbox_access_token or '').strip()
    if not token.startswith('pk.'):
        raise HTTPException(503, 'Add your Mapbox public access token in User Settings to enable address lookup.')
    return token


def _mapbox_reverse(latitude, longitude, token):
    query = urlencode({'longitude':longitude, 'latitude':latitude,
                       'access_token':token, 'permanent':'false', 'language':'en'})
    request = Request('https://api.mapbox.com/search/geocode/v6/reverse?' + query,
                      headers={'User-Agent':'Routario/1.0'})
    with urlopen(request, timeout=8) as response:
        return json.load(response)


@router.get('/geocoding/mapbox')
async def mapbox_configuration(response: Response, caller=Depends(get_current_user)):
    response.headers['Cache-Control'] = 'no-store'
    # Only a public pk. token is returned for Mapbox's browser tile requests.
    return {'public_token':_mapbox_token()}


@router.post('/devices/{device_id}/address')
async def lookup_device_address(
    device_id: int,
    coordinates: AddressLookup,
    response: Response,
    caller=Depends(verify_device_access),
    _=Depends(require_permission('view_devices')),
):
    token = _mapbox_token()
    response.headers['Cache-Control'] = 'no-store'
    try:
        result = await asyncio.to_thread(_mapbox_reverse, coordinates.latitude, coordinates.longitude, token)
    except HTTPError as error:
        if error.code in (401,403):
            raise HTTPException(503, 'Mapbox rejected this token. Check its permissions and URL restrictions.')
        if error.code == 429:
            raise HTTPException(503, 'Mapbox is rate-limiting address lookup. Please try again shortly.')
        raise HTTPException(502, 'Address lookup failed. Please try again.')
    except Exception:
        # Never expose/log the upstream URL, which contains the access token.
        raise HTTPException(502, 'Address lookup failed. Please try again.')
    features = result.get('features', []) if isinstance(result, dict) else []
    properties = features[0].get('properties', {}) if features else {}
    address = properties.get('full_address') or ', '.join(filter(None, [properties.get('name'), properties.get('place_formatted')]))
    if not address:
        raise HTTPException(404, 'No address found for this location. Please try again.')
    return {'device_id':device_id, 'latitude':coordinates.latitude,
            'longitude':coordinates.longitude, 'address':address,
            'attribution':'© Mapbox and its suppliers', 'provider':'mapbox', 'cacheable':False}
