from pathlib import Path
import base64
from contextlib import contextmanager
import hashlib
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import client_login
import client_session
import server_credentials
import server_query
from app import Application
from server_transport import Session,QueryProtocol as Protocol,QueryError,Transport

PROFILE = {'api_url':'https://prod-game.bluearchiveyostar.com:5000/api/',
           'gateway_url':'https://prod-gateway.bluearchiveyostar.com:5100/api/','bundle_version':'test'}
def session(uid,token):
    return Session(b'a'*16,b'b'*16,b'c'*32,b'd'*32,{'AccountServerId':int(uid),'MxToken':token})
def record():
    return {'GachaHistoryDBs':[{'RecruitedAt':'2026-11-26T11:57:31.532','ShopRecruitId':51091,
        'RecruitCount':1,'CharacterId':10000}]}
def credentials(uid='12345678',source='pc'):
    return server_credentials.Credentials('12345678901','private-sdk-token','device-id',uid,source,source)


class ProofTests(unittest.TestCase):
    def test_normal_and_signed_native_search_intervals(self):
        for hint in (0x1ABC0000,-(1<<63)+(1<<16)):
            answer = hint|12345
            question = base64.b32encode(hashlib.md5(str(answer).encode('utf-16-le')).digest()).decode().rstrip('=')
            self.assertEqual(client_login.solve_proof(question,hint),answer)

    def test_bad_challenges_and_oversized_work_rejected(self):
        for question,hint in [('A'*26,0),('A'*26,True),('A'*26,1<<30),('bad',65536)]:
            with self.assertRaises(ValueError):
                client_login.solve_proof(question,hint)

    def test_skip_checks_and_overridden_routes_rejected(self):
        transport = Transport('.',PROFILE)
        with patch.object(transport,'open_url') as opened:
            for protocol,fields in [(Protocol.Queuing_GetAuthTicket,{'PassCheck':True}),
                    (Protocol.Queuing_GetAuthTicket,{'PassCheckYostar':True}),
                    (Protocol.Account_CheckYostar,{'PassCookieResult':True}),
                    (Protocol.ProofToken_Submit,{'Answer':True}),
                    (Protocol.ProofToken_Submit,{'Answer':1,'Protocol':10001})]:
                with self.assertRaises(ValueError):transport.request(protocol,fields,session('12345678','token'))
            opened.assert_not_called()


class AccountSessionTests(unittest.TestCase):
    def test_emulator_aliases_are_deduplicated_without_merging_distinct_devices(self):
        import adb_capture
        boots={'127.0.0.1:16416':'boot-a','emulator-5556':'boot-a','127.0.0.1:16516':'boot-b'}
        class Adb:
            def __init__(self,_,serial=None):self.serial=serial
            def run(self,*args,**kwargs):return b'List of devices attached\n127.0.0.1:16416 device\nemulator-5556 device\n127.0.0.1:16516 device\n'
            def text(self,command,**kwargs):
                return boots[self.serial] if 'boot_id' in command else 'package:com.YostarJP.BlueArchive'
            def ensure_root(self):pass
            def shell(self,*args,**kwargs):
                uid='12345678' if boots[self.serial]=='boot-a' else '87654321'
                return ('<map><string name="login_uid">12345678901</string><string name="login_token">token</string>'
                        '<string name="roleUid">'+uid+'</string></map>').encode()
        with patch.object(adb_capture,'adb_path',return_value=Path('adb')), \
                patch.object(adb_capture,'configured_ports',return_value={}),patch.object(adb_capture,'Adb',Adb):
            found=server_credentials.from_emulators('.')
        self.assertEqual(len(found),2)
        self.assertEqual({item.game_account_id for item in found},{'12345678','87654321'})

    def test_application_updates_selected_account(self):
        with tempfile.TemporaryDirectory() as root:
            app=Application(root)
            payload=server_query.history_document('87654321',record())
            with patch.object(server_query,'query',return_value=payload) as query:
                app._capture('87654321')
            self.assertEqual(query.call_args.kwargs['account_id'],'87654321')
            self.assertEqual(app.job['account_id'],'87654321')

    def test_two_accounts_and_legacy_migration_remain_isolated(self):
        with tempfile.TemporaryDirectory() as root:
            import secret_store
            secret_store.save(Path(root)/client_session.FILE,client_session.encode(session('12345678','old-a'),PROFILE))
            self.assertEqual(client_session.load(root,'12345678')[0].session_key['MxToken'],'old-a')
            client_session.save(root,session('87654321','token-b'),PROFILE)
            client_session.save(root,session('12345678','new-a'),PROFILE)
            self.assertEqual(client_session.load(root,'12345678')[0].session_key['MxToken'],'new-a')
            self.assertEqual(client_session.load(root,'87654321')[0].session_key['MxToken'],'token-b')
            client_session.delete(root,'12345678')
            with self.assertRaises(ValueError):client_session.load(root,'12345678')
            self.assertEqual(client_session.accounts(root),['87654321'])

    def test_query_target_and_expiration_never_trigger_login_or_discovery(self):
        with tempfile.TemporaryDirectory() as root:
            for uid in ('12345678','87654321'):client_session.save(root,session(uid,'token-'+uid),PROFILE)
            seen=[]
            def request(_,protocol,fields,current):
                seen.append(current.session_key['AccountServerId'])
                if current.session_key['AccountServerId']==12345678:raise QueryError('expired',code=33004)
                return record()
            with patch.object(Transport,'request',request),patch.object(client_login,'login') as login, \
                    patch.object(server_credentials,'discover') as discover,patch('session_capture.capture') as capture:
                with self.assertRaisesRegex(QueryError,'手动重新登录'):server_query.query(root,account_id='12345678')
                result=server_query.query(root,account_id='87654321')
                self.assertEqual(result['account']['id'],'87654321')
                login.assert_not_called();discover.assert_not_called();capture.assert_not_called()
            self.assertEqual(seen,[12345678,87654321])

    def test_pc_a_and_emulator_b_are_both_listed_without_secrets(self):
        with tempfile.TemporaryDirectory() as root:
            pc=credentials('12345678','pc');adb=credentials('87654321','adb:127.0.0.1:5555')
            app=Application(root)
            with patch.object(server_credentials,'from_pc',return_value=pc), \
                    patch.object(server_credentials,'from_emulators',return_value=[adb]):
                listed=app.discover_login_accounts()
            self.assertEqual({item['account_id'] for item in listed},{'12345678','87654321'})
            self.assertNotIn('private-sdk-token',json.dumps(listed))
            self.assertNotIn('publisher_id',json.dumps(listed))
            with patch.object(client_login,'login',return_value=server_query.history_document('87654321',record())) as login:
                app._login(app.login_accounts[adb.id])
                self.assertEqual(login.call_args.args[1].game_account_id,'87654321')
                self.assertEqual(app.job['account_id'],'87654321')


class LoginFlowTests(unittest.TestCase):
    def test_proof_confirmation_replaces_initial_token_before_history_and_save(self):
        with tempfile.TemporaryDirectory() as root:
            game=Path(root)/'game';(game/'BlueArchive_Data/StreamingAssets/Xigncode').mkdir(parents=True)
            (game/'BlueArchive_Data/StreamingAssets/Xigncode/x3_x64.xem').touch()
            initial={'AccountServerId':12345678,'MxToken':'initial-token'}
            final={'AccountServerId':12345678,'MxToken':'final-token'}
            seen=[]
            def request(_,protocol,fields,current):
                seen.append(protocol)
                if protocol==Protocol.Queuing_GetAuthTicket:return {'EncryptedKey':base64.b64encode(b'c'*32).decode(),
                    'EncryptedIV':base64.b64encode(b'd'*32).decode(),'AuthTicket':'ticket'}
                if protocol==Protocol.Queuing_ProcessWaitingQueue:return {'EnterTicket':'enter','ServerSeed':'seed'}
                if protocol==Protocol.Account_CheckYostar:return {'ResultState':1,'SessionKey':initial}
                if protocol==Protocol.Account_Auth:return {'AccountDB':{},'SessionKey':initial}
                if protocol==Protocol.ProofToken_RequestQuestion:return {'Hint':65536,'Question':'test-question'}
                if protocol==Protocol.ProofToken_Submit:return {'SessionKey':final}
                if protocol==Protocol.Shop_GachaHistory:
                    self.assertEqual(current.session_key,final)
                    return record()
                self.fail('Unexpected protocol')
            class Lease(str):
                def set_user_info(self,value):self.asserted=value
            @contextmanager
            def cookie(*_):yield Lease('cookie')
            with patch.object(client_login,'configuration',return_value=('1.75.479435',PROFILE)), \
                    patch.object(Transport,'request',request),patch.object(client_login,'device_fields',return_value={}), \
                    patch.object(client_login.security_component,'cookie',cookie),patch.object(client_login,'solve_proof',return_value=65537):
                result=client_login.login(root,credentials(),str(game))
            self.assertEqual(result['loaded_count'],1)
            self.assertEqual(seen,list(Protocol))
            self.assertEqual(client_session.load(root,'12345678')[0].session_key,final)

    def test_wrong_account_is_rejected_before_auth_and_no_cache_is_written(self):
        with tempfile.TemporaryDirectory() as root:
            game=Path(root)/'game';(game/'BlueArchive_Data/StreamingAssets/Xigncode').mkdir(parents=True)
            (game/'BlueArchive_Data/StreamingAssets/Xigncode/x3_x64.xem').touch()
            @contextmanager
            def cookie(*_):yield 'cookie'
            replies=[{'EncryptedKey':base64.b64encode(b'c'*32).decode(),'EncryptedIV':base64.b64encode(b'd'*32).decode(),'AuthTicket':'ticket'},
                {'EnterTicket':'enter','ServerSeed':'seed'},
                {'ResultState':1,'SessionKey':{'AccountServerId':87654321,'MxToken':'token-b'}}]
            with patch.object(client_login,'configuration',return_value=('1.75.479435',PROFILE)), \
                    patch.object(Transport,'request',side_effect=replies) as request, \
                    patch.object(client_login.security_component,'cookie',cookie):
                with self.assertRaisesRegex(QueryError,'所选账号不一致'):client_login.login(root,credentials(),str(game))
            self.assertEqual(request.call_count,3)
            self.assertEqual(client_session.accounts(root),[])
            self.assertFalse((Path(root)/server_credentials.DIRECTORY).exists())

if __name__=='__main__':unittest.main()
