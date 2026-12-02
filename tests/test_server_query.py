from pathlib import Path
import base64
import datetime as dt
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import history_store
import server_query
import preferences
from app import Application
from server_transport import QueryError,QueryProtocol,Session,Transport,crc32,decrypt_aes,encrypt_aes

PROFILE = {'api_url':'https://prod-game.bluearchiveyostar.com:5000/api/',
           'gateway_url':'https://prod-gateway.bluearchiveyostar.com:5100/api/','bundle_version':'test'}


class ReadOnlyTransportTests(unittest.TestCase):
    def setUp(self):
        self.transport = Transport('.', PROFILE)
        self.session = Session(b'a' * 16, b'b' * 16, b'c' * 32, b'd' * 32,
                               {'AccountServerId': 12345678, 'MxToken': 'test-token'}, '12345678901')

    def test_mutating_and_raw_protocols_rejected_before_network(self):
        with patch.object(self.transport, 'open_url') as opened:
            for protocol in (10000, 10001, 10005, 10008, 10009, 10021, 10020, 'Shop_GachaHistory'):
                with self.assertRaises(ValueError):
                    self.transport.request(protocol, {}, self.session)
            opened.assert_not_called()

    def test_route_and_gameplay_fields_cannot_be_overridden(self):
        with patch.object(self.transport, 'open_url') as opened:
            for name in ('Protocol', 'SessionKey', 'AccountId', 'Hash', 'GoodsId', 'RecruitCount', 'ShopUniqueId'):
                with self.assertRaises(ValueError):
                    self.transport.request(QueryProtocol.Shop_GachaHistory, {name: 10001}, self.session)
            opened.assert_not_called()


    def test_game_endpoint_and_counter(self):
        request = self.transport.build_request(QueryProtocol.Shop_GachaHistory, {}, self.session)
        self.assertEqual(request.full_url, PROFILE['api_url'] + 'gateway')
        self.assertEqual(request.get_header('Cookie'), 'uuid=0')
        self.assertEqual(self.session.counter, 1)
        self.assertIsNone(request.get_header('Ks'))

    def test_aes_response_and_protocol_validation(self):
        body = json.dumps({'Protocol': 'Shop_GachaHistory', 'Packet': json.dumps({'GachaHistoryDBs': []})}).encode()
        encrypted = base64.b64encode(encrypt_aes(body, self.session.key, self.session.iv))
        self.transport.open_url = lambda _: io.BytesIO(encrypted)
        self.assertEqual(self.transport.request(QueryProtocol.Shop_GachaHistory, {}, self.session), {'GachaHistoryDBs': []})
        self.transport.open_url = lambda _: io.BytesIO(b'{"Protocol":"Shop_BuyGacha","Packet":{}}')
        with self.assertRaisesRegex(QueryError, '协议与查询不一致'):
            self.transport.request(QueryProtocol.Shop_GachaHistory, {}, self.session)

    def test_errors_do_not_include_server_secrets(self):
        self.transport.open_url = lambda _: io.BytesIO(b'{"Protocol":"Error","Packet":{"ErrorCode":33005,"Reason":"private-token"}}')
        with self.assertRaises(QueryError) as raised:
            self.transport.request(QueryProtocol.Shop_GachaHistory, {}, self.session)
        self.assertEqual(raised.exception.code, 33005)
        self.assertNotIn('private-token', str(raised.exception))

    def test_crc_and_aes(self):
        self.assertEqual(crc32(b'123456789'), 0x89A1897F)
        self.assertEqual(crc32(b''), 0)
        plain = b'query' * 9
        self.assertEqual(decrypt_aes(encrypt_aes(plain, self.session.key, self.session.iv), self.session.key, self.session.iv), plain)

    def test_server_routing_cookie_survives_followup_and_cached_session(self):
        seen = []
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers.get('Content-Length', '0')))
                cookie = self.headers.get('Cookie', '')
                seen.append(cookie)
                status = 200 if len(seen) == 1 or 'AWSALB=route-a' in cookie else 404
                body = b'{"Protocol":"Shop_GachaHistory","Packet":{"GachaHistoryDBs":[]}}'
                self.send_response(status)
                self.send_header('Set-Cookie', 'AWSALB=route-a; Path=/; HttpOnly')
                self.send_header('Set-Cookie', 'uuid=server-route; Path=/; HttpOnly')
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as root:
                preferences.save(root, {'proxy_mode': 'direct'})
                profile = {**PROFILE, 'api_url': f'http://127.0.0.1:{server.server_port}/api/'}
                transport = Transport(root, profile)
                for _ in range(2):
                    transport.request(QueryProtocol.Shop_GachaHistory, {}, self.session)
                self.assertTrue(any(cookie['name'] == 'AWSALB' for cookie in self.session.cookies))
                cached = Session(self.session.key, self.session.iv, self.session.encrypted_key, self.session.encrypted_iv,
                    self.session.session_key, self.session.publisher_id, self.session.counter, json.loads(json.dumps(self.session.cookies)))
                Transport(root, profile).request(QueryProtocol.Shop_GachaHistory, {}, cached)
                self.assertEqual(len(seen), 3)
                self.assertTrue(all('AWSALB=route-a' in cookie for cookie in seen[1:]))
                self.assertTrue(all('uuid=server-route' in cookie for cookie in seen[1:]))
        finally:
            server.shutdown()
            server.server_close()


class RecordTests(unittest.TestCase):
    def test_datetime_keeps_seventh_digit(self):
        self.assertEqual(server_query.recruited_ticks('2026-11-26T11:57:31.5320001Z'), 639312910515320001)
        self.assertEqual(server_query.recruited_ticks('2026-11-26T20:57:31.5320001+09:00'), 639312910515320001)
        self.assertEqual(server_query.recruited_ticks('2026-11-26T11:57:31.532'), 639312910515320000)

    def test_server_records_merge_with_pc_or_adb_records(self):
        record = {'RecruitedAt': '2026-11-26T11:57:31.532', 'ShopRecruitId': 51091,
                  'RecruitCount': 10, 'SeqInBatch': 9, 'CharacterId': 10000}
        payload = server_query.history_document('12345678', {'GachaHistoryDBs': [record]})
        previous = [{**payload['records'][0], 'Name': '已保存角色'}]
        rows, added, duplicates = history_store.merge_records(previous, payload['records'])
        self.assertEqual((len(rows), added, duplicates), (1, 0, 1))

    def test_more_than_one_hundred_records_preserved(self):
        records = []
        start = dt.datetime(2026, 11, 26)
        for batch in range(21):
            for sequence in range(10):
                records.append({'RecruitedAt': (start + dt.timedelta(minutes=batch)).isoformat(), 'ShopRecruitId': 51091,
                                'RecruitCount': 10, 'SeqInBatch': sequence, 'CharacterId': 10000})
        payload = server_query.history_document('12345678', {'GachaHistoryDBs': records})
        merged, added, duplicates = history_store.merge_records(payload['records'][:100], payload['records'])
        self.assertEqual((len(merged), added, duplicates), (210, 110, 100))

    def test_bad_payload_is_not_empty_history(self):
        for packet in ({}, {'GachaHistoryDBs': None}, {'GachaHistoryDBs': {}}):
            with self.assertRaises(QueryError):
                server_query.history_document('12345678', packet)

    def test_server_omits_zero_sequence(self):
        record = {'RecruitedAt': '2026-11-26T11:57:31.532', 'ShopRecruitId': 51091,
                  'RecruitCount': 10, 'CharacterId': 10000}
        payload = server_query.history_document('12345678', {'GachaHistoryDBs': [record]})
        self.assertEqual(payload['records'][0]['SeqInBatch'], 0)


class MethodRoutingTests(unittest.TestCase):
    def payload(self):
        return {'account': {'id': '12345678'}, 'records': [
            {'RecruitedAtTicks': 639312910515320000, 'ShopRecruitId': 51091,
             'RecruitCount': 1, 'SeqInBatch': 0, 'CharacterId': 10000}], 'loaded_count': 1, 'source': 'server'}

    def test_default_uses_credentials_without_process_detection(self):
        with tempfile.TemporaryDirectory() as root:
            app = Application(root)
            with patch.object(server_query, 'query', return_value=self.payload()) as query, \
                    patch('adb_capture.discover') as discover, patch.object(app, '_capture_pc') as pc:
                app._capture()
                query.assert_called_once()
                discover.assert_not_called()
                pc.assert_not_called()
            self.assertEqual(app.job['state'], 'complete')
            self.assertEqual(app.job['source'], 'server')
            self.assertEqual(app.job['account_id'], '12345678')

    def test_process_choice_keeps_pc_capture(self):
        with tempfile.TemporaryDirectory() as root:
            preferences.save(root, {'extraction_method': 'process', 'input_source': 'pc'})
            app = Application(root)
            with patch.object(server_query, 'query') as query, patch.object(app, '_capture_pc') as pc:
                app._capture()
                pc.assert_called_once()
                query.assert_not_called()

    def test_process_choice_keeps_adb_capture(self):
        with tempfile.TemporaryDirectory() as root:
            preferences.save(root, {'extraction_method': 'process', 'input_source': 'adb'})
            app = Application(root)
            payload = {**self.payload(), 'source': 'adb'}
            with patch.object(server_query, 'query') as query, patch('adb_capture.discover', return_value=[]), \
                    patch('adb_capture.capture', return_value=payload) as adb, patch.object(app, '_capture_pc') as pc:
                app._capture()
                adb.assert_called_once()
                query.assert_not_called()
                pc.assert_not_called()
            self.assertEqual(app.job['state'], 'complete')
            self.assertEqual(app.job['source'], 'adb')

    def test_failed_credential_query_preserves_history_and_does_not_fall_back(self):
        with tempfile.TemporaryDirectory() as root:
            app = Application(root)
            app.store.merge(self.payload())
            before = app.store.path('12345678').read_bytes()
            with patch.object(server_query, 'query', side_effect=QueryError('HTTP 404')), \
                    patch('adb_capture.discover') as discover, patch.object(app, '_capture_pc') as pc:
                app._capture()
                discover.assert_not_called()
                pc.assert_not_called()
            self.assertEqual(app.job['state'], 'error')
            self.assertEqual(app.store.path('12345678').read_bytes(), before)

if __name__=='__main__':
    unittest.main()
