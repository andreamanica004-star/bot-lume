"""Calendari gratuiti: feed Airbnb in lettura, archivio Airtable, vista Google.

I link sorgente sono segreti di configurazione. Nessuna scrittura ai portali.
Un evento sparito dal feed non libera automaticamente una camera.
"""
import datetime as dt
import hashlib
import json
import re
import time
from zoneinfo import ZoneInfo
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request
from calendar_engine import nights
from calendar_store import ArchiveUnavailable, EXPECTED


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('Reindirizzamento calendario non consentito.')


def parse_calendar(text):
    lines=[]
    for line in text.replace('\r\n','\n').split('\n'):
        if line.startswith((' ','\t')) and lines: lines[-1]+=line[1:]
        else: lines.append(line)
    if not lines or lines[0]!='BEGIN:VCALENDAR' or 'END:VCALENDAR' not in lines:
        raise ValueError('Calendario incompleto.')
    event=None; result=[]; seen=set()
    for line in lines:
        if line=='BEGIN:VEVENT':
            if event is not None: raise ValueError('Evento non valido.')
            event={}
        elif line=='END:VEVENT':
            if event is None: raise ValueError('Evento non valido.')
            if any(k in event for k in ('RRULE','RDATE','EXDATE','RECURRENCE-ID')):
                raise ValueError('Ricorrenza da verificare.')
            uid=event.get('UID','')
            if not uid or uid in seen or len(uid)>1000: raise ValueError('Riferimento duplicato o assente.')
            seen.add(uid)
            dates=[]
            for name in ('DTSTART','DTEND'):
                params,value=event[name]
                if params!='VALUE=DATE' or not re.fullmatch(r'\d{8}',value): raise ValueError('Servono date a notte intera.')
                dates.append(dt.datetime.strptime(value,'%Y%m%d').date().isoformat())
            nights(*dates)
            status=event.get('STATUS',('', 'CONFIRMED'))[1]
            if status not in ('CONFIRMED','CANCELLED','TENTATIVE'):raise ValueError('Stato sconosciuto.')
            result.append({'uid':uid,'start':dates[0],'end':dates[1],
                           'cancelled':status=='CANCELLED',
                           'reserved':event.get('SUMMARY',('',''))[1].casefold()=='reserved'})
            event=None
        elif event is not None and ':' in line:
            key,value=line.split(':',1); name,_,params=key.partition(';')
            # Multiple attendee/alarm descriptions are irrelevant; essential fields are unique.
            if name in ('UID','DTSTART','DTEND','STATUS','SUMMARY','RRULE','RDATE','EXDATE','RECURRENCE-ID'):
                if name in event: raise ValueError('Campo duplicato.')
                event[name]=(params,value) if name!='UID' else value
    if event is not None: raise ValueError('Evento incompleto.')
    return result


class CalendarBridge:
    def __init__(self,store,feeds,transport=None,clock=time.monotonic):
        self.store=store; self.feeds=feeds; self.transport=transport; self.clock=clock
        self.active=False; self.attempt=None; self.last_success=None; self.error=None; self.review=0
        codes=set()
        for f in feeds:
            u=urlsplit(f['url']); code=f['room_id']
            if code not in EXPECTED or code in codes or not re.fullmatch(r'\d+',str(f['listing_id'])):
                raise ValueError('Mappatura calendari non valida.')
            if u.scheme!='https' or u.netloc not in ('www.airbnb.it','www.airbnb.com') or u.username or u.fragment:
                raise ValueError('Sorgente calendario non autorizzata.')
            if u.path!=f"/calendar/ical/{f['listing_id']}.ics": raise ValueError('Annuncio non corrispondente.')
            codes.add(code)
        if codes!=set(EXPECTED): raise ValueError('Servono i cinque calendari verificati.')

    def read(self,f):
        if self.transport: raw=self.transport(f['url'])
        else:
            with build_opener(NoRedirect()).open(Request(f['url'],headers={'User-Agent':'Lume-Calendar/1.0'}),timeout=12) as r:
                raw=r.read(1_000_001)
        if isinstance(raw,bytes):raw=raw.decode('utf-8-sig')
        if len(raw.encode())>1_000_000:raise ValueError('Calendario troppo grande.')
        return f,parse_calendar(raw)

    def refresh(self,force=False):
        with self.store.lock:
            if self.active:return
            if not force and self.attempt is not None and self.clock()-self.attempt<300:return
            self.attempt=self.clock(); self.active=True
            try:
                if self.store.uncertain:raise ValueError('Archivio da verificare.')
                # All feeds must parse before any archive write. A timeout is never an empty calendar.
                with ThreadPoolExecutor(max_workers=5) as pool: parsed=list(pool.map(self.read,self.feeds))
                with self.store.snapshot() as (_,rooms,sources):
                    rows=list(sources.values())
                byref={r['fields']['RIFERIMENTO UNIVOCO']:r for r in rows}
                operations=[]; present=set(); review=0
                for feed,events in parsed:
                    room=feed['room_id']; linked=rooms[room]['id']; typ=EXPECTED[room][0]
                    for event in events:
                        ref='airbnb:ical:'+str(feed['listing_id'])+':'+hashlib.sha256(event['uid'].encode()).hexdigest()
                        present.add(ref); previous=byref.get(ref)
                        if previous:
                            f=previous['fields']
                            if f.get('ORIGINE')!='airbnb-ical' or f.get('STANZA')!=[linked]:raise ValueError('Identità sorgente incoerente.')
                            if event['cancelled']:
                                if f['STATO']!='cancelled':operations.append((previous['id'],{'STATO':'cancelled','REVISIONE':f.get('REVISIONE',1)+1}))
                            elif f['STATO']=='cancelled' or f['CHECK-IN']!=event['start'] or f['CHECK-OUT']!=event['end']:
                                # Preserve the old interval too until a human verifies the date change.
                                start=min(f['CHECK-IN'],event['start']);end=max(f['CHECK-OUT'],event['end']);nights(start,end)
                                note='Date modificate nel feed: intervallo prudenziale conservato; verificare Airbnb prima di liberare notti.'
                                if f['CHECK-IN']!=start or f['CHECK-OUT']!=end or f['STATO']!='confirmed' or f.get('NOTE')!=note:
                                    operations.append((previous['id'],{'CHECK-IN':start,'CHECK-OUT':end,'STATO':'confirmed','NOTE':note,'REVISIONE':f.get('REVISIONE',1)+1}))
                                review+=1
                            continue
                        if event['cancelled']:continue
                        # Echoes of our private blocks must not consume the same room twice.
                        covered=any(r['fields'].get('STATO')=='confirmed' and r['fields'].get('STANZA')==[linked]
                                    and r['fields']['CHECK-IN']<=event['start'] and r['fields']['CHECK-OUT']>=event['end']
                                    for r in rows)
                        if covered:continue
                        fields={'RIFERIMENTO UNIVOCO':ref,'NOME OSPITE':'Airbnb · soggiorno da verificare' if event['reserved'] else 'Blocco Airbnb · dettagli non disponibili',
                                'STANZA':[linked],'TIPOLOGIA':typ,'CHECK-IN':event['start'],'CHECK-OUT':event['end'],
                                'CANALE':'airbnb','STATO':'confirmed','TIPO':'block','REVISIONE':1,'ORIGINE':'airbnb-ical',
                                'NOTE':'Date dal feed ufficiale Airbnb; partenza esclusa. Nessun pagamento o nome ospite dedotto. Eventuali rimozioni richiedono verifica.'}
                        operations.append((None,fields))
                for row in rows:
                    f=row['fields']
                    if f.get('ORIGINE')=='airbnb-ical' and f['STATO']=='confirmed' and f['RIFERIMENTO UNIVOCO'] not in present:
                        note='Evento non più presente nel feed: blocco conservato. Verificare cancellazione nel portale prima di liberare la camera.'
                        review+=1
                        if f.get('NOTE')!=note:operations.append((row['id'],{'NOTE':note,'REVISIONE':f.get('REVISIONE',1)+1}))
                if operations and not self.store.writes:raise ValueError('Aggiornamenti archivio disattivati.')
                for rid,fields in operations:
                    try:
                        saved=self.store.bookings_table.update(rid,fields) if rid else self.store.bookings_table.create(fields)
                        if not saved.get('id'):raise ValueError()
                    except Exception:
                        self.store.uncertain=True
                        raise
                self.review=review; self.error=None;self.last_success=dt.datetime.now(dt.timezone.utc).isoformat()
            except Exception:
                self.error='Lettura calendari non verificata. Ultimi blocchi conservati; nuovi inserimenti sospesi.'
            finally:self.active=False

    def status(self):
        return {'channel':'airbnb','state':'error' if self.error else 'ok' if self.last_success else 'unconfigured',
                'last_success':self.last_success,'last_attempt':self.last_success,'last_error':self.error,
                'method':'Cinque feed Airbnb · lettura alla riapertura, cache 5 minuti · nessuna scrittura al portale',
                'review':self.review}


def calendar_bytes(store,room_id=None):
    today=dt.datetime.now(ZoneInfo('Europe/Rome')).date();start=today-dt.timedelta(days=30);end=today+dt.timedelta(days=699)
    state=store.state(start.isoformat(),end.isoformat())
    if store.bridge and store.bridge.error:raise ArchiveUnavailable('Feed temporaneamente non verificabile: conservare i blocchi precedenti.')
    stamp=dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    rows=['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//Lume//Calendario unico//IT','CALSCALE:GREGORIAN','METHOD:PUBLISH',
          'X-WR-CALNAME:Lumè - Calendario unico','X-WR-TIMEZONE:Europe/Rome']
    names={r['id']:r['name'] for r in state['rooms']}
    for r in sorted(state['reservations'],key=lambda x:x['id']):
        if room_id and r['room_id']!=room_id:continue
        name=names.get(r['room_id'],'Camera da assegnare')
        # Free/busy only: no guest names, amounts, contacts, notes or external IDs.
        title=(name+' - occupata').replace('\\','\\\\').replace(',','\\,').replace(';','\\;').replace('\n','\\n').replace('\r','')
        rows.extend(['BEGIN:VEVENT','UID:'+hashlib.sha256(r['id'].encode()).hexdigest()+'@lume-calendar',
                     'DTSTAMP:'+stamp,'DTSTART;VALUE=DATE:'+r['check_in'].replace('-',''),
                     'DTEND;VALUE=DATE:'+r['check_out'].replace('-',''),'SEQUENCE:'+str(r['revision']),
                     'SUMMARY:'+title,'STATUS:CONFIRMED','TRANSP:OPAQUE','X-LUME-ORIGIN:lume','END:VEVENT'])
    rows.append('END:VCALENDAR')
    # RFC5545 line folding counts octets, including accented room names.
    folded=[]
    for line in rows:
        chunk=b''
        for char in line:
            b=char.encode()
            if len(chunk)+len(b)>75:folded.append(chunk);chunk=b' '+b
            else:chunk+=b
        folded.append(chunk)
    return b'\r\n'.join(folded)+b'\r\n'
