"""Airtable è l'unico archivio. SQLite temporaneo serve solo al calcolo verificato."""
from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import tempfile
import threading
from calendar_engine import Store, ROOM_TYPES, Conflict, cents, nights, now

EXPECTED = {typ+'-'+str(i+1):(typ,cap) for typ,_,count,cap in ROOM_TYPES for i in range(count)}

class ArchiveUnavailable(ValueError):
    pass

class CalendarStore:
    def __init__(self, rooms_table, bookings_table, writes=False):
        self.rooms_table, self.bookings_table = rooms_table, bookings_table
        self.writes = writes
        self.lock = threading.RLock()
        self.uncertain = False
        self.bridge = None

    @contextmanager
    def snapshot(self):
        if self.bridge is not None and not self.bridge.active:
            self.bridge.refresh()
        try:
            raw_rooms = self.rooms_table.all()
            raw_rows = self.bookings_table.all()
        except Exception:
            raise ArchiveUnavailable('Archivio non raggiungibile. Non posso verificare la disponibilità.') from None
        rooms, links, sources = {}, {}, {}
        try:
            for r in raw_rooms:
                f=r['fields']; code=f['CODICE']; name=f['NOME STANZA'].strip()
                if code not in EXPECTED or code in rooms or not name:
                    raise ValueError()
                typ, cap = EXPECTED[code]
                if f['TIPOLOGIA'] != typ or type(f['CAPIENZA MAX']) is not int or f['CAPIENZA MAX'] != cap:
                    raise ValueError()
                rooms[code]={'id':r['id'],'name':name,'type_id':typ,'max_guests':cap,
                             'provisional':0 if f.get('MAPPATURA CONFERMATA') is True else 1}
                links[r['id']]=code
            if set(rooms) != set(EXPECTED): raise ValueError()
        except Exception:
            raise ArchiveUnavailable('Le cinque camere non sono verificabili. Nessuna disponibilità presunta.') from None
        with tempfile.TemporaryDirectory(prefix='lume-calcolo-') as temp:
            model=Store(Path(temp)/'calcolo.sqlite')
            with model.transaction() as c:
                for code,r in rooms.items():
                    c.execute('UPDATE rooms SET name=?,provisional=? WHERE id=?',(r['name'],r['provisional'],code))
                references=set()
                for row in raw_rows:
                    try:
                        f=row['fields']; ref=f['RIFERIMENTO UNIVOCO'].strip()
                        if not ref or len(ref)>240 or ref in references: raise ValueError()
                        references.add(ref)
                        status=f['STATO']; channel=f['CANALE']; kind=f['TIPO']
                        if status not in ('confirmed','cancelled') or channel not in ('direct','booking','expedia','airbnb','private_block') or kind not in ('reservation','block'):
                            raise ValueError()
                        start,end=f['CHECK-IN'],f['CHECK-OUT']; nights(start,end)
                        linked=f.get('STANZA',[])
                        if not isinstance(linked,list) or len(linked)>1: raise ValueError()
                        room=links[linked[0]] if linked else None
                        typ=f['TIPOLOGIA']
                        if typ not in [r[0] for r in ROOM_TYPES] or (room and EXPECTED[room][0]!=typ): raise ValueError()
                        guests=f.get('NUMERO OSPITI')
                        cap=next(r[3] for r in ROOM_TYPES if r[0]==typ)
                        if guests is not None and (type(guests) is not int or not 1<=guests<=cap): raise ValueError()
                        rev=f.get('REVISIONE',1)
                        if type(rev) is not int or rev<1: raise ValueError()
                        total=cents(f.get('PREZZO TOTALE'),True); paid=cents(f.get('ACCONTO VERSATO'),True)
                        payout=cents(f.get('ACCREDITO PREVISTO'),True)
                        if total is not None and paid is not None and paid>total: raise ValueError()
                        guest=str(f.get('NOME OSPITE') or ('Blocco privato' if kind=='block' else ref)).strip()
                        if not guest or len(guest)>160: raise ValueError()
                        source_channel='direct' if channel=='private_block' else channel
                        origin='explicit' if room else 'pool'
                        c.execute('''INSERT INTO reservations(id,channel,source_id,revision,fingerprint,room_id,type_id,guest,check_in,check_out,guests,total_cents,paid_cents,payout_cents,status,kind,origin,updated_at)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                          (row['id'],source_channel,ref,rev,hashlib.sha256(ref.encode()).hexdigest(),room,typ,guest,start,end,guests,total,paid,payout,status,kind,origin,now()))
                        sources[row['id']]=row
                    except Exception:
                        raise ArchiveUnavailable('Un record dell’archivio ha dati mancanti o duplicati: verifica prima di vendere una camera.') from None
                model._allocate(c)
            yield model,rooms,sources

    def state(self,start,end):
        with self.lock, self.snapshot() as (model,rooms,sources):
            result=model.state(start,end)
        result['warning']='Calendario unico Lumè. Booking, Expedia e Airbnb non sono sincronizzati: verifica i portali prima di confermare. Nessun aggiornamento automatico ai portali.'
        if self.bridge:
            result['connections']=[x for x in result['connections'] if x['channel']!='airbnb']+[self.bridge.status()]
            result['warning']='Archivio unico Airtable. I feed Airbnb aggiornano i blocchi alla lettura; Google Calendar è una vista. Booking ed Expedia vanno verificati e adeguati manualmente.'
            if self.bridge.error:result['warning']+=' '+self.bridge.error
            if self.bridge.review:result['warning']+=' Ci sono modifiche o rimozioni Airbnb da verificare: i blocchi restano conservati.'
        result['storage']='airtable'
        result['writes_enabled']=self.writes and not self.uncertain and not (self.bridge and self.bridge.error)
        return result

    def _allowed(self):
        if self.bridge:
            self.bridge.refresh()
            if self.bridge.error:raise ArchiveUnavailable(self.bridge.error)
        if not self.writes: raise ValueError('Inserimenti disattivati durante la preparazione del calendario unico.')
        if self.uncertain: raise ArchiveUnavailable('Un salvataggio ha esito incerto: verifica Airtable prima di altri inserimenti.')

    def save_direct(self,payload,rid=None):
        with self.lock:
            self._allowed()
            if payload.get('portals_checked') is not True:
                raise ValueError('Conferma di aver verificato e adeguato i calendari dei portali.')
            if type(payload.get('guests')) is not int:
                raise ValueError('Indica un numero intero di ospiti.')
            request_id=str(payload.get('request_id',''))
            if not rid and (not request_id.startswith('direct:') or not 15<=len(request_id)<=200):
                raise ValueError('Manca il riferimento della richiesta. Riapri il modulo.')
            with self.snapshot() as (model,rooms,sources):
                if rid and rid not in sources: raise ValueError('Prenotazione non trovata.')
                if not rid:
                    previous=[r for r in sources.values() if r['fields']['RIFERIMENTO UNIVOCO']==request_id]
                    if previous:
                        f=previous[0]['fields']; room=rooms.get(payload.get('room_id'))
                        same=(room and f.get('STANZA')==[room['id']] and f.get('CHECK-IN')==payload.get('check_in') and f.get('CHECK-OUT')==payload.get('check_out') and
                              f.get('NOME OSPITE')==str(payload.get('guest','')).strip() and f.get('NUMERO OSPITI')==payload.get('guests') and
                              cents(f.get('PREZZO TOTALE'),True)==cents(payload.get('total')) and cents(f.get('ACCONTO VERSATO'),True)==cents(payload.get('paid')))
                        if same and f.get('STATO')=='confirmed': return previous[0]['id']
                        raise Conflict('Riferimento già usato con dati diversi. Nessun duplicato creato.')
                calculated=model.save_direct(payload,rid)
                with model.db() as c: saved=dict(c.execute('SELECT * FROM reservations WHERE id=?',(calculated,)).fetchone())
                f={'RIFERIMENTO UNIVOCO':sources[rid]['fields']['RIFERIMENTO UNIVOCO'] if rid else request_id,
                   'NOME OSPITE':saved['guest'],'STANZA':[rooms[saved['room_id']]['id']], 'TIPOLOGIA':saved['type_id'],
                   'CHECK-IN':saved['check_in'],'CHECK-OUT':saved['check_out'],'NUMERO OSPITI':saved['guests'],
                   'PREZZO TOTALE':saved['total_cents']/100,'ACCONTO VERSATO':saved['paid_cents']/100,
                   'CANALE':'direct','STATO':'confirmed','TIPO':'reservation','REVISIONE':saved['revision'],
                   'ORIGINE':'app-lume','NOTE':sources[rid]['fields'].get('NOTE','') if rid else 'Portali verificati manualmente dal titolare.'}
            try:
                record=self.bookings_table.update(rid,f) if rid else self.bookings_table.create(f)
                if not record.get('id'): raise ValueError()
                return record['id']
            except Exception:
                self.uncertain=True
                raise ArchiveUnavailable('Esito del salvataggio incerto. Non riprovo: verifica l’archivio prima di reinserire.') from None

    def cancel_direct(self,rid,revision):
        with self.lock:
            self._allowed()
            with self.snapshot() as (model,rooms,sources):
                model.cancel_direct(rid,revision)
            try:
                self.bookings_table.update(rid,{'STATO':'cancelled','REVISIONE':revision+1})
            except Exception:
                self.uncertain=True
                raise ArchiveUnavailable('Esito dell’annullamento incerto: verifica Airtable. Non riprovo.') from None

    def rename_room(self,rid,name):
        with self.lock:
            self._allowed()
            name=str(name).strip()
            if not name or len(name)>80: raise ValueError('Nome camera non valido.')
            with self.snapshot() as (model,rooms,sources):
                if rid not in rooms: raise ValueError('Camera non trovata.')
                record=rooms[rid]['id']
            try: self.rooms_table.update(record,{'NOME STANZA':name})
            except Exception: raise ArchiveUnavailable('Modifica del nome non verificata. Ricarica prima di riprovare.') from None

    def simulation(self,start,end):
        state=self.state(start,end)
        return {'simulated':True,'sent':False,'targets':{c:state['inventory'] for c in ('booking','expedia')}}
