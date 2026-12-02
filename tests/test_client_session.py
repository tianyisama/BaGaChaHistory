from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import client_session
import preferences
import server_query
from server_transport import Session, QueryError
from app import Application

PROFILE={'api_url':'https://prod-game.bluearchiveyostar.com:5000/api/',
         'gateway_url':'https://prod-gateway.bluearchiveyostar.com:5100/api/','bundle_version':'test'}
def session():
    return Session(b'a'*16,b'b'*16,b'c'*32,b'd'*32,{'AccountServerId':12345678,'MxToken':'private-token'},'12345678')
def reply():
    return {'GachaHistoryDBs':[{'RecruitedAt':'2026-11-26T11:57:31.532','ShopRecruitId':51091,
                              'RecruitCount':1,'CharacterId':10000}]}

class ClientSessionTests(unittest.TestCase):
    def test_about_reports_real_sources_without_account_secrets(self):
        with tempfile.TemporaryDirectory() as root:
            data=Application(root).about()
            self.assertEqual(data['license'],'MIT')
            self.assertEqual(data['repository'],'https://github.com/tianyisama/BaGaChaHistory')
            self.assertEqual(len(data['game_data_revision']),40)
            self.assertNotIn('session_key',data)
            self.assertNotIn('account_id',data)
    def test_encode_roundtrip_and_status_never_exposes_secrets(self):
        decoded,profile=client_session.decode(client_session.encode(session(),PROFILE))
        self.assertEqual(decoded.key,b'a'*16)
        self.assertEqual(profile,PROFILE)
        with patch.object(client_session,'load',return_value=(decoded,profile)):
            self.assertEqual(client_session.status('.'),{'ready':True,'account_id':'12345678'})

    def test_untrusted_endpoints_and_invalid_keys_rejected(self):
        candidate=client_session.encode(session(),PROFILE)
        candidate['profile']={**PROFILE,'api_url':'https://example.com/api/'}
        with self.assertRaises(ValueError):
            client_session.decode(candidate)
        candidate=client_session.encode(session(),PROFILE)
        candidate['session']['key']='YWJj'
        with self.assertRaises(ValueError):
            client_session.decode(candidate)

    def test_cached_query_does_not_read_process_or_sdk_credentials(self):
        with tempfile.TemporaryDirectory() as root, patch('client_session.load',return_value=(session(),PROFILE)), \
                patch('client_session.save'), patch('server_query.Transport') as transport, \
                patch('session_capture.capture') as capture, patch('adb_capture.discover') as discover:
            transport.return_value.request.return_value=reply()
            document=server_query.query(root)
            self.assertEqual(document['loaded_count'],1)
            capture.assert_not_called();discover.assert_not_called()

    def test_expiration_requires_initialization_without_automatic_capture(self):
        with patch('client_session.load',return_value=(session(),PROFILE)), patch('client_session.save'), \
                patch('server_query.Transport') as transport,patch('session_capture.capture') as capture:
            transport.return_value.request.side_effect=QueryError('expired',code=33005)
            with self.assertRaisesRegex(QueryError,'手动重新登录'):
                server_query.query('.')
            capture.assert_not_called()

    def test_pc_initialization_verifies_before_saving(self):
        with tempfile.TemporaryDirectory() as root:
            preferences.save(root,{'input_source':'pc'})
            app=Application(root)
            with patch('session_capture.capture',return_value=[client_session.encode(session(),PROFILE)]) as capture, \
                    patch('app.client_session.save') as save,patch('server_transport.Transport.request',return_value=reply()):
                app._initialize_session()
                capture.assert_called_once();save.assert_called_once()
            self.assertEqual(app.job['state'],'complete')
            self.assertEqual(app.job['total'],1)

    def test_failed_initialization_does_not_replace_existing_session(self):
        with tempfile.TemporaryDirectory() as root:
            preferences.save(root,{'input_source':'pc'})
            app=Application(root)
            with patch('session_capture.capture',return_value=[client_session.encode(session(),PROFILE)]), \
                    patch('app.client_session.save') as save, \
                    patch('server_transport.Transport.request',side_effect=QueryError('expired',code=33004)):
                app._initialize_session()
                save.assert_not_called()
            self.assertEqual(app.job['state'],'error')
            self.assertEqual(app.store.accounts(),[])

    def test_adb_initialization_keeps_pc_reader_unused(self):
        with tempfile.TemporaryDirectory() as root:
            preferences.save(root,{'input_source':'adb'})
            app=Application(root)
            with patch('adb_capture.discover',return_value=[]), \
                    patch('adb_capture.capture_session',return_value=[client_session.encode(session(),PROFILE)]) as adb, \
                    patch('session_capture.capture') as pc, patch('app.client_session.save'), \
                    patch('server_transport.Transport.request',return_value=reply()):
                app._initialize_session()
                adb.assert_called_once();pc.assert_not_called()
            self.assertEqual(app.job['state'],'complete')

if __name__=='__main__':
    unittest.main()
