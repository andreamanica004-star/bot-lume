"""Local reservation store. No OTA write transport exists in this application."""
import contextlib
import datetime as dt
import hashlib
import json
import os
import sqlite3
import uuid
from decimal import Decimal, InvalidOperation

CHANNELS = ('booking', 'expedia', 'direct')
ROOM_TYPES = [('balcone', 'Matrimoniale con balcone', 2, 2),
              ('finestra', 'Matrimoniale con finestra', 2, 2),
              ('tripla', 'Tripla', 1, 3)]

def now():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def date(value):
    try:
        return dt.date.fromisoformat(value)
    except (ValueError, TypeError):
        raise ValueError('Data non valida: usa anno-mese-giorno.')

def nights(start, end):
    a, b = date(start), date(end)
    if b <= a or (b-a).days > 730:
        raise ValueError('Il check-out deve seguire il check-in; massimo 730 notti.')
    return [(a+dt.timedelta(days=i)).isoformat() for i in range((b-a).days)]

def cents(value, optional=False):
    if value is None or value == '':
        if optional:
            return None
        raise ValueError('Inserisci l’importo.')
    try:
        n = Decimal(str(value).replace(',', '.'))
        if not n.is_finite() or n < 0 or n > 1000000 or n != n.quantize(Decimal('.01')):
            raise ValueError()
        return int(n * 100)
    except (InvalidOperation, ValueError):
        raise ValueError('Importo non valido: usa al massimo due decimali, da zero in poi.')

class Conflict(ValueError):
    pass

class Store:
    def __init__(self, path):
        self.path = str(path)
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        with self.db() as c:
            c.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS rooms(id TEXT PRIMARY KEY, name TEXT NOT NULL, type_id TEXT NOT NULL,
              max_guests INTEGER NOT NULL, provisional INTEGER NOT NULL DEFAULT 1);
            CREATE TABLE IF NOT EXISTS reservations(id TEXT PRIMARY KEY, channel TEXT NOT NULL,
              source_id TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1, fingerprint TEXT NOT NULL,
              room_id TEXT, type_id TEXT NOT NULL, guest TEXT NOT NULL, check_in TEXT NOT NULL,
              check_out TEXT NOT NULL, guests INTEGER, total_cents INTEGER, paid_cents INTEGER,
              payout_cents INTEGER, status TEXT NOT NULL DEFAULT 'confirmed', kind TEXT NOT NULL DEFAULT 'reservation',
              origin TEXT, updated_at TEXT NOT NULL, UNIQUE(channel, source_id));
            CREATE TABLE IF NOT EXISTS connections(channel TEXT PRIMARY KEY, state TEXT NOT NULL DEFAULT 'unconfigured',
              last_success TEXT, last_attempt TEXT, last_error TEXT, method TEXT NOT NULL DEFAULT 'Non collegato');
            CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, at TEXT NOT NULL, action TEXT NOT NULL,
              entity_id TEXT, channel TEXT);
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
            ''')
            for typ, name, count, cap in ROOM_TYPES:
                for i in range(count):
                    rid = typ + '-' + str(i+1)
                    c.execute('INSERT OR IGNORE INTO rooms VALUES(?,?,?,?,1)',
                              (rid, name + (' '+str(i+1) if count > 1 else ''), typ, cap))
            for channel in CHANNELS[:2]:
                c.execute('INSERT OR IGNORE INTO connections(channel) VALUES(?)', (channel,))
        os.chmod(self.path, 0o600)

    @contextlib.contextmanager
    def db(self):
        c = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        c.execute('PRAGMA busy_timeout=15000')
        try:
            yield c
        finally:
            c.close()

    @contextlib.contextmanager
    def transaction(self):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            try:
                yield c
                c.commit()
            except BaseException:
                c.rollback()
                raise

    def log(self, c, action, rid=None, channel=None):
        # Never guest names, money, credentials, raw events or URLs.
        c.execute('INSERT INTO audit(at,action,entity_id,channel) VALUES(?,?,?,?)',
                  (now(), action, rid, channel))

    def _allocate(self, c):
        """Assign unassigned OTA stays to physical rooms; direct/explicit stays are fixed.
        Small exact backtracking per room type avoids greedy false conflicts. If the pool
        is over capacity, retain every booking and flag unassigned stays instead of dropping.
        """
        for typ, _, _, _ in ROOM_TYPES:
            room_ids = [r[0] for r in c.execute('SELECT id FROM rooms WHERE type_id=? ORDER BY id', (typ,))]
            rows = [dict(r) for r in c.execute("SELECT * FROM reservations WHERE type_id=? AND status='confirmed' ORDER BY check_in,check_out,id", (typ,))]
            # OTA allocations made by this planner can be recalculated after modification/cancellation.
            variable = [r for r in rows if r['origin'] == 'pool']
            fixed = [r for r in rows if r['origin'] != 'pool' and r['room_id']]
            assigned = {room: [] for room in room_ids}
            for r in fixed:
                assigned[r['room_id']].append(r)
            result = {}
            best = {}
            attempts = 0
            def solve(i):
                nonlocal best, attempts
                attempts += 1
                if attempts > 20000:
                    return False
                if len(result) > len(best):
                    best = dict(result)
                if i == len(variable):
                    return True
                r = variable[i]
                for room in room_ids:
                    if all(r['check_in'] >= x['check_out'] or r['check_out'] <= x['check_in'] for x in assigned[room]):
                        assigned[room].append(r); result[r['id']] = room
                        if solve(i+1):
                            return True
                        assigned[room].pop(); result.pop(r['id'], None)
                return False
            # Bound expensive pathological feeds; interval pools max two identical rooms.
            if len(variable) <= 200:
                solve(0)
            if len(result) != len(variable):
                # Preserve most possible nonconflicting stays, flag overflow. A complete
                # solution is attempted above before using deterministic greedy fallback.
                result = {}; assigned = {room: [r for r in fixed if r['room_id']==room] for room in room_ids}
                for r in variable:
                    for room in room_ids:
                        if all(r['check_in'] >= x['check_out'] or r['check_out'] <= x['check_in'] for x in assigned[room]):
                            assigned[room].append(r); result[r['id']] = room; break
            for r in variable:
                c.execute('UPDATE reservations SET room_id=? WHERE id=?', (result.get(r['id']), r['id']))

    def save_direct(self, payload, rid=None):
        start, end = payload.get('check_in'), payload.get('check_out')
        nights(start, end)
        guest = str(payload.get('guest', '')).strip()
        if not guest or len(guest)>160:
            raise ValueError('Inserisci un nome o riferimento, massimo 160 caratteri.')
        try:
            guests = int(payload['guests'])
        except (ValueError, TypeError, KeyError):
            raise ValueError('Indica il numero di ospiti.')
        total, paid = cents(payload.get('total')), cents(payload.get('paid'))
        if paid > total:
            raise ValueError('Il pagamento non può superare il totale.')
        with self.transaction() as c:
            room = c.execute('SELECT * FROM rooms WHERE id=?', (payload.get('room_id'),)).fetchone()
            if not room or not 1 <= guests <= room['max_guests']:
                raise ValueError('Camera o numero di ospiti non valido.')
            if rid:
                old = c.execute('SELECT * FROM reservations WHERE id=?', (rid,)).fetchone()
                if not old or old['channel'] != 'direct' or old['status'] != 'confirmed':
                    raise ValueError('Prenotazione privata attiva non trovata.')
                if payload.get('revision') != old['revision']:
                    raise Conflict('La prenotazione è stata modificata: riapri i dati aggiornati.')
            else:
                old = None
                rid = uuid.uuid4().hex
            # Fixed room overlaps; also reserve capacity for unassigned source bookings.
            overlap = c.execute("SELECT id FROM reservations WHERE status='confirmed' AND room_id=? AND id!=? AND check_in<? AND check_out>? LIMIT 1",
                                (room['id'], rid, end, start)).fetchone()
            if overlap:
                raise Conflict('Questa camera è già occupata nel periodo scelto.')
            capacity = c.execute('SELECT COUNT(*) FROM rooms WHERE type_id=?', (room['type_id'],)).fetchone()[0]
            for day in nights(start, end):
                busy = c.execute("SELECT COUNT(*) FROM reservations WHERE type_id=? AND status='confirmed' AND id!=? AND check_in<=? AND check_out>?",
                                 (room['type_id'], rid, day, day)).fetchone()[0]
                if busy >= capacity:
                    raise Conflict('Tipologia esaurita o in conflitto con una prenotazione del portale.')
            fields = (room['id'], room['type_id'], guest, start, end, guests, total, paid, now())
            if old:
                c.execute('UPDATE reservations SET room_id=?,type_id=?,guest=?,check_in=?,check_out=?,guests=?,total_cents=?,paid_cents=?,updated_at=?,revision=revision+1 WHERE id=?', fields+(rid,))
            else:
                c.execute('''INSERT INTO reservations(id,channel,source_id,fingerprint,room_id,type_id,guest,check_in,check_out,guests,total_cents,paid_cents,origin,updated_at)
                VALUES(?,'direct',?,'direct',?,?,?,?,?,?,?,?, 'direct',?)''', (rid,rid)+fields)
            self._allocate(c)
            self.log(c, 'direct_updated' if old else 'direct_created', rid, 'direct')
        return rid

    def cancel_direct(self, rid, revision):
        with self.transaction() as c:
            r=c.execute("SELECT * FROM reservations WHERE id=? AND channel='direct' AND status='confirmed'", (rid,)).fetchone()
            if not r:
                raise ValueError('Prenotazione privata non trovata.')
            if r['revision'] != revision:
                raise Conflict('Dati cambiati: riapri la prenotazione prima di annullare.')
            c.execute("UPDATE reservations SET status='cancelled', revision=revision+1, updated_at=? WHERE id=?", (now(),rid))
            self._allocate(c); self.log(c,'direct_cancelled',rid,'direct')

    def ingest(self, channel, events, method='Importazione manuale verificata'):
        """Atomic official-feed/manual snapshot import. No implicit cancellation on absence.
        Callers must normalize events and provide stable source_id and monotonic revision.
        """
        if channel not in CHANNELS[:2]:
            raise ValueError('Canale non supportato.')
        with self.transaction() as c:
            changed=0
            for raw in events:
                e=dict(raw)
                if e.get('origin') == 'lume':
                    continue  # never import an echo of our own block
                sid=str(e.get('source_id','')).strip()
                typ=e.get('type_id')
                if not sid or len(sid)>240 or typ not in [r[0] for r in ROOM_TYPES]:
                    raise ValueError('Riferimento o tipologia non valido.')
                nights(e.get('check_in'), e.get('check_out'))
                rev=int(e.get('revision',1))
                if rev<1: raise ValueError('Revisione non valida.')
                status=e.get('status','confirmed')
                kind=e.get('kind','reservation')
                if status not in ('confirmed','cancelled') or kind not in ('reservation','block'):
                    raise ValueError('Stato o tipo evento non valido.')
                rid=e.get('room_id')
                cap=next(r[3] for r in ROOM_TYPES if r[0]==typ)
                if rid and not c.execute('SELECT 1 FROM rooms WHERE id=? AND type_id=?',(rid,typ)).fetchone():
                    raise ValueError('Abbinamento camera non valido.')
                n=e.get('guests')
                if n is not None and not 1<=int(n)<=cap:
                    raise ValueError('Numero ospiti non valido.')
                total=cents(e.get('total'),True); paid=cents(e.get('paid'),True); payout=cents(e.get('payout'),True)
                if paid is not None and total is not None and paid>total:
                    raise ValueError('Pagamento superiore al totale.')
                guest=str(e.get('guest') or ('Blocco del portale' if kind=='block' else 'Riferimento '+sid))[:160]
                normalized=[sid,typ,rid,guest,e['check_in'],e['check_out'],n,total,paid,payout,status,kind]
                fingerprint=hashlib.sha256(json.dumps(normalized,ensure_ascii=False).encode()).hexdigest()
                old=c.execute('SELECT * FROM reservations WHERE channel=? AND source_id=?',(channel,sid)).fetchone()
                if old and rev<old['revision']:
                    continue
                if old and fingerprint==old['fingerprint']:
                    if rev>old['revision']:
                        c.execute('UPDATE reservations SET revision=? WHERE id=?',(rev,old['id']))
                        self.log(c,'source_revision',old['id'],channel)
                    continue
                if old and rev==old['revision']:
                    raise Conflict('Revisione identica con contenuti differenti: importazione da verificare.')
                internal=old['id'] if old else uuid.uuid4().hex
                vals=(rev,fingerprint,rid,typ,guest,e['check_in'],e['check_out'],n,total,paid,payout,status,kind,'explicit' if rid else 'pool',now())
                if old:
                    c.execute('UPDATE reservations SET revision=?,fingerprint=?,room_id=?,type_id=?,guest=?,check_in=?,check_out=?,guests=?,total_cents=?,paid_cents=?,payout_cents=?,status=?,kind=?,origin=?,updated_at=? WHERE id=?',vals+(internal,))
                else:
                    c.execute('''INSERT INTO reservations(revision,fingerprint,room_id,type_id,guest,check_in,check_out,guests,total_cents,paid_cents,payout_cents,status,kind,origin,updated_at,id,channel,source_id)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',vals+(internal,channel,sid))
                self.log(c,'source_event',internal,channel); changed+=1
            self._allocate(c)
            stamp=now()
            state='manual' if method.startswith('Importazione manuale') else 'ok'
            c.execute('UPDATE connections SET state=?,last_success=?,last_attempt=?,last_error=NULL,method=? WHERE channel=?',(state,stamp,stamp,method,channel))
        return changed

    def connection_failure(self, channel):
        with self.transaction() as c:
            c.execute("UPDATE connections SET state='error',last_attempt=?,last_error='Connessione non riuscita. Ultimi dati conservati.' WHERE channel=?",(now(),channel))
            self.log(c,'connection_failed',None,channel)

    def rename_room(self, rid, name):
        name=str(name).strip()
        if not name or len(name)>80: raise ValueError('Nome camera non valido.')
        with self.transaction() as c:
            if not c.execute('SELECT 1 FROM rooms WHERE id=?',(rid,)).fetchone(): raise ValueError('Camera non trovata.')
            c.execute('UPDATE rooms SET name=?,provisional=0 WHERE id=?',(name,rid))
            self.log(c,'room_renamed',rid)

    def state(self, start, end):
        days=nights(start,end)
        with self.db() as c:
            rooms=[dict(r) for r in c.execute('SELECT * FROM rooms ORDER BY CASE type_id WHEN \'balcone\' THEN 0 WHEN \'finestra\' THEN 1 ELSE 2 END,id')]
            rows=[dict(r) for r in c.execute("SELECT * FROM reservations WHERE status='confirmed' AND check_in<? AND check_out>? ORDER BY check_in,id",(end,start))]
            connections=[dict(r) for r in c.execute('SELECT * FROM connections ORDER BY channel')]
        for connection in connections:
            stamp=connection['last_success']
            connection['age_seconds']=int((dt.datetime.now(dt.timezone.utc)-dt.datetime.fromisoformat(stamp)).total_seconds()) if stamp else None
            connection['stale']=connection['state']=='ok' and (connection['age_seconds'] is None or connection['age_seconds']>900)
        conflicts=[]
        for i,r in enumerate(rows):
            r['conflict']=not bool(r['room_id'])
            if not r['room_id']: conflicts.append({'id':r['id'],'reason':'Capienza esaurita: nessuna camera assegnabile'})
            for q in rows[:i]:
                if r['room_id'] and r['room_id']==q['room_id'] and r['check_in']<q['check_out'] and r['check_out']>q['check_in']:
                    r['conflict']=q['conflict']=True
                    conflicts.append({'id':r['id'],'other_id':q['id'],'reason':'Sovrapposizione sulla stessa camera'})
        inventory=[]
        for typ,name,capacity,_ in ROOM_TYPES:
            for day in days:
                busy=sum(1 for r in rows if r['type_id']==typ and r['check_in']<=day<r['check_out'])
                inventory.append({'type_id':typ,'date':day,'capacity':capacity,'occupied':busy,'remaining':max(0,capacity-busy),'overbooked':busy>capacity})
        return {'rooms':rooms,'reservations':rows,'connections':connections,'conflicts':conflicts,'inventory':inventory,
                'timezone':'Europe/Rome','portal_writes_enabled':False,'mapping_confirmed':False,
                'warning':'Calendario locale incompleto: portali non sincronizzati automaticamente. Verifica sui portali prima di confermare una nuova prenotazione.'}

    def simulation(self, start, end):
        state=self.state(start,end)
        # Desired absolute residual inventory, not incremental decrements. Retried jobs
        # cannot subtract twice. No HTTP client or production write transport is called.
        return {'simulated':True,'sent':False,'portal_writes_enabled':False,
                'targets':{c:state['inventory'] for c in CHANNELS[:2]}}

    def write_to_portal(self, *args, **kwargs):
        raise PermissionError('Scritture ai portali reali disattivate in questa versione.')
