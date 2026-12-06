import hashlib
import http.client
import json
import secrets
import threading
import unittest
from http.server import ThreadingHTTPServer
from app_server import App,handler_for
import test_calendar_store as fixtures
from calendar_engine import Conflict
from assistant_ai import answer,confirm

class HTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        salt=bytes.fromhex('21'*32)
        cls.auth=json.dumps({'salt':salt.hex(),'hash':hashlib.pbkdf2_hmac('sha256',b'test-only-password',salt,310000).hex()})
    def setUp(self):
        self.app=App(self.auth,'http://127.0.0.1:1')
        self.server=ThreadingHTTPServer(('127.0.0.1',0),handler_for(self.app))
        self.port=self.server.server_port;self.app.host='127.0.0.1:'+str(self.port);self.app.origin='http://'+self.app.host
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()
    def tearDown(self):self.server.shutdown();self.server.server_close();self.thread.join()
    def request(self,path,body=None,headers=None):
        c=http.client.HTTPConnection('127.0.0.1',self.port)
        h=headers or {}
        if body is not None:h={'Content-Type':'application/json',**h}
        c.request('POST' if body is not None else 'GET',path,body=json.dumps(body) if body is not None else None,headers=h)
        r=c.getresponse();raw=r.read();out=(r.status,dict(r.getheaders()),raw);c.close();return out
    def login(self):
        status,h,b=self.request('/api/login',{'password':'test-only-password'})
        self.assertEqual(status,200)
        return {'Cookie':h['Set-Cookie'].split(';')[0],'X-CSRF-Token':json.loads(b)['csrf']}
    def test_calendar_requires_login(self):
        status,_,body=self.request('/api/state');self.assertEqual(status,401);self.assertNotIn(b'reservations',body)
    def test_login_and_session(self):
        h=self.login();status,_,body=self.request('/api/session',headers=h)
        self.assertEqual(status,200);self.assertTrue(json.loads(body)['authenticated'])
    def test_credentials_not_exposed_in_login_page(self):
        status,_,body=self.request('/');self.assertEqual(status,200);self.assertNotIn(b'test-only-password',body)
    def test_unauthorized_writes_rejected(self):
        status,_,_=self.request('/api/direct',{});self.assertEqual(status,401)
    def test_csrf_required(self):
        h=self.login();h.pop('X-CSRF-Token')
        status,_,_=self.request('/api/direct',{},h);self.assertEqual(status,403)
    def test_cross_origin_denied(self):
        status,_,_=self.request('/api/login',{'password':'test-only-password'},{'Origin':'https://evil.example'})
        self.assertEqual(status,403)
    def test_wrong_host_denied(self):
        status,_,_=self.request('/',headers={'Host':'evil.example'});self.assertEqual(status,403)
    def test_missing_archive_is_not_empty_calendar(self):
        h=self.login();status,_,body=self.request('/api/state',headers=h)
        self.assertEqual(status,503);self.assertNotIn(b'reservations',body)
    def test_logout_invalidates_cookie(self):
        h=self.login();self.request('/api/logout',{},h)
        status,_,_=self.request('/api/state',headers=h);self.assertEqual(status,401)
    def test_no_pwa_caching_of_private_records(self):
        status,_,body=self.request('/sw.js');self.assertEqual(status,200)
        self.assertNotIn(b'cache.put',body);self.assertNotIn(b'cache.add',body)
    def test_session_cookie_is_http_only(self):
        status,h,_=self.request('/api/login',{'password':'test-only-password'})
        self.assertIn('HttpOnly',h['Set-Cookie']);self.assertIn('SameSite=Strict',h['Set-Cookie'])
    def test_invalid_password_rate_limited(self):
        for _ in range(10):self.request('/api/login',{'password':'wrong'})
        status,_,_=self.request('/api/login',{'password':'wrong'});self.assertEqual(status,429)
    def test_calendar_feed_requires_private_capability(self):
        fixture=fixtures.CalendarTests('test_exact_five_rooms');fixture.setUp()
        self.app.store=fixture.store;self.app.calendar_token='x'*48
        fixture.store.save_direct(fixture.payload)
        status,_,_=self.request('/calendar/wrong/lume.ics');self.assertEqual(status,404)
        status,_,_=self.request('/api/calendar-link');self.assertEqual(status,401)
        status,h,body=self.request('/calendar/'+'x'*48+'/lume.ics')
        self.assertEqual(status,200);self.assertIn('text/calendar',h['Content-Type'])
        self.assertNotIn(b'Ospite test',body);self.assertIn(b'VALUE=DATE:20270115',body)

class AITests(unittest.TestCase):
    def setUp(self):
        fixture=fixtures.CalendarTests('test_exact_five_rooms');fixture.setUp()
        self.rooms,self.rows,self.store,self.payload=fixture.rooms,fixture.rows,fixture.store,fixture.payload
        self.app=type('App',(),{'store':self.store,'gemini_key':None,'gemini_model':'test','lock':threading.Lock()})()
        self.session={'drafts':{}}
    def parser(self,*args):
        return {'action':'booking','stanza':'balcone-1','check_in':'2027-01-12','check_out':'2027-01-15','nome_ospite':'Ospite test','numero_ospiti':2,'prezzo_totale':200,'acconto_versato':0}
    def test_ai_proposes_but_does_not_write(self):
        result=answer(self.app,{'message':'test'},self.session,self.parser)
        self.assertIn('draft_id',result);self.assertEqual(self.rows.calls,0)
    def test_ai_confirmation_rechecks_availability(self):
        result=answer(self.app,{'message':'test'},self.session,self.parser)
        self.store.save_direct(self.payload)
        with self.assertRaises(Conflict):confirm(self.app,{'draft_id':result['draft_id'],'portals_checked':True},self.session)
        self.assertEqual(self.rows.calls,1)
    def test_ai_no_portal_claim_without_ack(self):
        result=answer(self.app,{'message':'test'},self.session,self.parser)
        with self.assertRaises(ValueError):confirm(self.app,{'draft_id':result['draft_id']},self.session)
        self.assertEqual(self.rows.calls,0)
    def test_ai_missing_key_does_not_send_data(self):
        result=answer(self.app,{'message':'test'},self.session)
        self.assertIn('chiave Gemini',result['reply']);self.assertEqual(self.rows.calls,0)

if __name__=='__main__':unittest.main()
