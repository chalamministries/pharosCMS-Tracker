"""Run independently so protocol-test module stubs do not affect ORM imports."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlparse, parse_qs
import io
import json

os.environ.setdefault('DATABASE_URL', 'sqlite+aiosqlite:///:memory:')
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
with patch('pkgutil.iter_modules', return_value=[]):
    from routes.geocoding import router, _mapbox_reverse
from core.auth import get_current_user, verify_device_access


class AddressLookupTests(unittest.TestCase):
    def setUp(self):
        self.app=FastAPI();self.app.include_router(router)
        self.app.dependency_overrides[get_current_user]=lambda:SimpleNamespace(is_admin=True)
        self.client=TestClient(self.app)
        self.coordinates={'latitude':38,'longitude':-9}
        self.token_patch=patch('routes.geocoding.get_settings',return_value=SimpleNamespace(mapbox_access_token='pk.test.stub'))
        self.settings=self.token_patch.start();self.addCleanup(self.token_patch.stop)
        self.result={'features':[{'properties':{'full_address':'Example Road'}}]}

    def test_success_uses_requested_coordinates(self):
        with patch('routes.geocoding._mapbox_reverse',return_value=self.result) as provider:
            response=self.client.post('/api/devices/1/address',json=self.coordinates)
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json()['address'],'Example Road')
        provider.assert_called_once_with(38,-9,'pk.test.stub')
        self.assertEqual(response.headers['cache-control'],'no-store')
        self.assertFalse(response.json()['cacheable'])

    def test_authentication_and_device_access_are_required(self):
        self.app.dependency_overrides.clear()
        self.assertEqual(self.client.post('/api/devices/1/address',json=self.coordinates).status_code,401)
        self.app.dependency_overrides[get_current_user]=lambda:SimpleNamespace(is_admin=True)
        def denied():raise HTTPException(403,'Device access denied')
        self.app.dependency_overrides[verify_device_access]=denied
        with patch('routes.geocoding._mapbox_reverse') as provider:
            self.assertEqual(self.client.post('/api/devices/1/address',json=self.coordinates).status_code,403)
            provider.assert_not_called()

    def test_invalid_coordinates_are_rejected_before_provider_call(self):
        with patch('routes.geocoding._mapbox_reverse') as provider:
            for point in ({'latitude':91,'longitude':0},{'latitude':0,'longitude':181},{'latitude':'NaN','longitude':0}):
                self.assertEqual(self.client.post('/api/devices/1/address',json=point).status_code,422)
            provider.assert_not_called()

    def test_unconfigured_or_secret_token_is_not_exposed_or_used(self):
        with patch('routes.geocoding._mapbox_reverse') as provider:
            for token in (None,'','sk.secret'):
                self.settings.return_value.mapbox_access_token=token
                self.assertEqual(self.client.post('/api/devices/1/address',json=self.coordinates).status_code,503)
                config=self.client.get('/api/geocoding/mapbox')
                self.assertEqual(config.status_code,503);self.assertNotIn('sk.secret',config.text)
            provider.assert_not_called()

    def test_missing_address_and_provider_error(self):
        with patch('routes.geocoding._mapbox_reverse',return_value={'features':[]}) as provider:
            self.assertEqual(self.client.post('/api/devices/1/address',json=self.coordinates).status_code,404)
            provider.side_effect=TimeoutError()
            self.assertEqual(self.client.post('/api/devices/1/address',json=self.coordinates).status_code,502)

    def test_public_map_configuration_requires_login_and_is_not_cached(self):
        response=self.client.get('/api/geocoding/mapbox')
        self.assertEqual(response.json()['public_token'],'pk.test.stub')
        self.assertEqual(response.headers['cache-control'],'no-store')
        self.app.dependency_overrides.clear()
        self.assertEqual(self.client.get('/api/geocoding/mapbox').status_code,401)

    def test_reverse_request_uses_v6_named_coordinates_and_temporary_results(self):
        with patch('routes.geocoding.urlopen',return_value=io.BytesIO(json.dumps(self.result).encode())) as fetch:
            self.assertEqual(_mapbox_reverse(38,-9,'pk.test.stub'),self.result)
        url=fetch.call_args.args[0].full_url
        self.assertEqual(urlparse(url).path,'/search/geocode/v6/reverse')
        query=parse_qs(urlparse(url).query)
        self.assertEqual(query['longitude'],['-9']);self.assertEqual(query['latitude'],['38'])
        self.assertEqual(query['permanent'],['false'])

    def test_mapbox_rejection_and_rate_limit_do_not_leak_token(self):
        for code in (401,403,429):
            with patch('routes.geocoding._mapbox_reverse',side_effect=HTTPError('https://example.test/?access_token=secret',code,'error',{},None)):
                response=self.client.post('/api/devices/1/address',json=self.coordinates)
            self.assertEqual(response.status_code,503);self.assertNotIn('access_token',response.text)


if __name__=='__main__':unittest.main()
