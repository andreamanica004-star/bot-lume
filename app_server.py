"""App privata Lumè: sessioni protette, archivio unico Airtable, nessun writer OTA."""
import argparse
import datetime as dt
import hashlib
import hmac
import http.cookies
import json
import os
from pathlib import Path
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs
from zoneinfo import ZoneInfo
from calendar_store import CalendarStore, ArchiveUnavailable
from calendar_engine import Conflict

BASE=Path(__file__).resolve().parent

class App:
    def __init__(self,auth,base_url,store=None,gemini_key=None,gemini_model='gemini-3.5-flash-lite',calendar_token=None):
        self.auth=json.loads(auth)
        if set(self.auth)!= {'salt','hash'} or len(bytes.fromhex(self.auth['salt']))<16 or len(bytes.fromhex(self.auth['hash']))!=32:
            raise ValueError('Configurazione accesso non valida.')
        u=urlparse(base_url)
        if u.scheme!='https' and not (u.scheme=='http' and u.hostname in ('127.0.0.1','localhost')):
            raise ValueError('Serve un indirizzo HTTPS valido.')
        if not u.netloc or u.path not in ('','/') or u.query or u.fragment or u.username:
            raise ValueError('Indirizzo pubblico non valido.')
        self.origin=u.scheme+'://'+u.netloc; self.host=u.netloc; self.secure=u.scheme=='https'
        self.store=store; self.gemini_key=gemini_key; self.gemini_model=gemini_model
        self.sessions={};self.attempts=[];self.lock=threading.Lock()
        if calendar_token and (len(calendar_token)<40 or not all(c.isalnum() or c in '-_' for c in calendar_token)):
            raise ValueError('Configurazione calendario non valida.')
        self.calendar_token=calendar_token

    def password(self,password):
        if not isinstance(password,str) or len(password)>300:return False
        candidate=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(self.auth['salt']),310000).hex()
        return hmac.compare_digest(candidate,self.auth['hash'])


def handler_for(app):
    class Handler(BaseHTTPRequestHandler):
        server_version='Lume'
        def log_message(self,*args):pass
        def reply(self,status,data=None,headers=None,raw=None,content_type='application/json; charset=utf-8'):
            body=raw if raw is not None else (b'' if data is None else json.dumps(data,ensure_ascii=False).encode())
            self.send_response(status)
            self.send_header('Content-Type',content_type);self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer')
            self.send_header('X-Frame-Options','DENY')
            self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'; manifest-src 'self'; worker-src 'self'")
            for k,v in (headers or {}).items():self.send_header(k,v)
            self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        def allowed(self):
            if self.headers.get('Host')!=app.host:
                self.reply(403,{'error':'Destinazione non autorizzata.'});return False
            origin=self.headers.get('Origin')
            if origin and origin!=app.origin:
                self.reply(403,{'error':'Origine non autorizzata.'});return False
            return True
        def session(self):
            jar=http.cookies.SimpleCookie()
            try:jar.load(self.headers.get('Cookie',''))
            except http.cookies.CookieError:return None
            token=jar.get('lume_session')
            with app.lock:
                now=time.time()
                app.sessions={key:value for key,value in app.sessions.items() if value['expiry']>now}
                return app.sessions.get(token.value) if token else None
        def body(self):
            try:
                n=int(self.headers.get('Content-Length','0'))
                if n<1 or n>16000 or not self.headers.get('Content-Type','').startswith('application/json'):raise ValueError()
                value=json.loads(self.rfile.read(n))
                if not isinstance(value,dict):raise ValueError()
                return value
            except Exception:raise ValueError('Richiesta non valida.') from None
        def archive(self):
            if app.store is None:raise ArchiveUnavailable('Collegamento al calendario in preparazione. Nessuna disponibilità ancora verificata.')
            return app.store
        def do_GET(self):
            if not self.allowed():return
            p=urlparse(self.path);q=parse_qs(p.query)
            if p.path.startswith('/calendar/'):
                parts=p.path.split('/')
                if len(parts)!=4 or not app.calendar_token or not hmac.compare_digest(parts[2],app.calendar_token) or parts[3]!='lume.ics':
                    self.reply(404,{'error':'Calendario non trovato.'});return
                try:
                    from calendar_bridge import calendar_bytes
                    self.reply(200,raw=calendar_bytes(self.archive()),content_type='text/calendar; charset=utf-8')
                except Exception:self.reply(503,{'error':'Calendario non verificabile. Conservare i dati precedenti.'})
                return
            if p.path=='/healthz':self.reply(200,{'status':'ok','archive_configured':app.store is not None});return
            if p.path=='/api/session':
                s=self.session();self.reply(200,{'authenticated':bool(s),'csrf':s['csrf'] if s else None});return
            if p.path.startswith('/api/'):
                if not self.session():self.reply(401,{'error':'Accedi per continuare.'});return
                try:
                    if q.get('mode',['real'])[0]!='real':raise ValueError('La demo non è l’archivio operativo.')
                    today=dt.datetime.now(ZoneInfo('Europe/Rome')).date()
                    start=q.get('start',[today.isoformat()])[0];end=q.get('end',[(today+dt.timedelta(days=31)).isoformat()])[0]
                    if p.path=='/api/state':
                        result=self.archive().state(start,end);result.update(mode='real',today=today.isoformat());self.reply(200,result)
                    elif p.path=='/api/simulation':self.reply(200,self.archive().simulation(start,end))
                    elif p.path=='/api/calendar-link':
                        self.reply(200,{'url':app.origin+'/calendar/'+app.calendar_token+'/lume.ics' if app.calendar_token else None,
                                        'note':'Vista dei blocchi, senza nomi ospiti o importi. Il link è riservato. Google decide quando aggiornare la sottoscrizione.'})
                    else:self.reply(404,{'error':'Pagina non trovata.'})
                except ArchiveUnavailable as e:self.reply(503,{'error':str(e)})
                except (ValueError,TypeError) as e:self.reply(400,{'error':str(e)})
                except Exception:self.reply(503,{'error':'Archivio non verificabile. Nessuna disponibilità presunta.'})
                return
            assets={'/':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','text/javascript; charset=utf-8'),'/style.css':('style.css','text/css; charset=utf-8'),'/manifest.webmanifest':('manifest.webmanifest','application/manifest+json'),'/sw.js':('sw.js','text/javascript; charset=utf-8'),'/icon.svg':('icon.svg','image/svg+xml'),'/icon-192.png':('icon-192.png','image/png'),'/icon-512.png':('icon-512.png','image/png')}
            if p.path not in assets:self.reply(404,{'error':'Pagina non trovata.'});return
            filename,ctype=assets[p.path]
            self.reply(200,raw=(BASE/'static'/filename).read_bytes(),content_type=ctype)
        def do_POST(self):
            if not self.allowed():return
            try:payload=self.body()
            except ValueError as e:self.reply(400,{'error':str(e)});return
            path=urlparse(self.path).path
            if path=='/api/login':
                with app.lock:
                    app.attempts=[t for t in app.attempts if t>time.time()-300]
                    blocked=len(app.attempts)>=10
                    if not blocked:app.attempts.append(time.time())
                if blocked:self.reply(429,{'error':'Troppi tentativi. Attendi cinque minuti.'});return
                if not app.password(payload.get('password')):self.reply(401,{'error':'Password non corretta.'});return
                token=secrets.token_urlsafe(32);s={'csrf':secrets.token_urlsafe(32),'expiry':time.time()+12*3600,'drafts':{}}
                with app.lock:app.sessions[token]=s;app.attempts=[]
                cookie='lume_session='+token+'; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200'+('; Secure' if app.secure else '')
                self.reply(200,{'authenticated':True,'csrf':s['csrf']},{'Set-Cookie':cookie});return
            s=self.session()
            if not s:self.reply(401,{'error':'Accedi per continuare.'});return
            if not hmac.compare_digest(self.headers.get('X-CSRF-Token',''),s['csrf']):self.reply(403,{'error':'Sessione non valida: ricarica.'});return
            try:
                if path=='/api/logout':
                    with app.lock:app.sessions={k:v for k,v in app.sessions.items() if v is not s}
                    self.reply(200,{'ok':True},{'Set-Cookie':'lume_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'+('; Secure' if app.secure else '')});return
                if path=='/api/direct':rid=self.archive().save_direct(payload,payload.get('id'));self.reply(200,{'id':rid});return
                if path=='/api/cancel':self.archive().cancel_direct(payload.get('id'),payload.get('revision'));self.reply(200,{'ok':True});return
                if path=='/api/room':self.archive().rename_room(payload.get('id'),payload.get('name'));self.reply(200,{'ok':True});return
                if path=='/api/chat':
                    from assistant_ai import answer
                    self.reply(200,answer(app,payload,s));return
                if path=='/api/chat/confirm':
                    from assistant_ai import confirm
                    self.reply(200,confirm(app,payload,s));return
                self.reply(404,{'error':'Operazione non disponibile.'})
            except Conflict as e:self.reply(409,{'error':str(e)})
            except ArchiveUnavailable as e:self.reply(503,{'error':str(e)})
            except (ValueError,TypeError,KeyError) as e:self.reply(400,{'error':str(e)})
            except Exception:self.reply(503,{'error':'Operazione non verificata. Controlla l’archivio prima di riprovare.'})
    return Handler


def main():
    port=int(os.environ.get('PORT','8080'))
    auth=os.environ.get('LUME_WEB_AUTH','')
    if not auth:raise SystemExit('Manca LUME_WEB_AUTH: accesso bloccato per sicurezza.')
    token=os.environ.get('AIRTABLE_TOKEN','').strip();store=None
    if token:
        from pyairtable import Api
        api=Api(token,timeout=(5,20),retry_strategy=None)
        base=os.environ.get('AIRTABLE_BASE_ID','appYInLFTdPTs2Zxy')
        store=CalendarStore(api.table(base,os.environ.get('AIRTABLE_ROOMS_TABLE','tbldU3YhaAguHRY51')),
                            api.table(base,os.environ.get('AIRTABLE_BOOKINGS_TABLE','tbla6Fh8bw598Wo6V')),
                            writes=os.environ.get('ENABLE_BOOKING_WRITES','false').lower()=='true')
        feeds=os.environ.get('LUME_AIRBNB_FEEDS','')
        if feeds:
            from calendar_bridge import CalendarBridge
            store.bridge=CalendarBridge(store,json.loads(feeds))
    app=App(auth,os.environ.get('PUBLIC_BASE_URL','https://bot-lume-1.onrender.com'),store,
            os.environ.get('GEMINI_KEY'),os.environ.get('GEMINI_MODEL','gemini-3.5-flash-lite'),os.environ.get('LUME_CALENDAR_TOKEN'))
    server=ThreadingHTTPServer(('0.0.0.0',port),handler_for(app));server.daemon_threads=True
    print('Lumè app privata pronta. Nessuna connessione Telegram o scrittura OTA.',flush=True)
    server.serve_forever()

if __name__=='__main__':main()
