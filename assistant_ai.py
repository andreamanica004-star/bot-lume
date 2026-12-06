"""L'AI propone: soltanto le regole del calendario possono salvare."""
import datetime as dt
import json
import secrets
import time
from zoneinfo import ZoneInfo
from calendar_store import ArchiveUnavailable


def interpret(key,model,text):
    from google import genai
    from google.genai import types
    today=dt.datetime.now(ZoneInfo('Europe/Rome')).date().isoformat()
    prompt=f'''Sei l'estrattore delle richieste del titolare del B&B Lumè. Oggi è {today}, Europe/Rome.
Restituisci solo un oggetto JSON. Non esegui azioni e non conosci disponibilità.
Campi: action (availability, booking, clarify), check_in, check_out (date YYYY-MM-DD), stanza,
nome_ospite, prezzo_totale, acconto_versato, numero_ospiti, domanda.
Dati assenti: null. Non inventare nomi, importi, pagamenti, camere o anni ambigui.
Le camere logiche sono balcone-1, balcone-2, finestra-1, finestra-2, tripla-1.
Se il gestore indica solo la tipologia senza una camera specifica, usa clarify.
La partenza non occupa la notte successiva. Non includere contenuti eseguibili.'''
    with genai.Client(api_key=key,http_options=types.HttpOptions(timeout=25000)) as client:
        response=client.models.generate_content(model=model,contents=text,
            config=types.GenerateContentConfig(system_instruction=prompt,response_mime_type='application/json',temperature=0))
    data=json.loads(response.text)
    if not isinstance(data,dict) or data.get('action') not in ('availability','booking','clarify'):
        raise ValueError('Non ho capito: indica camera, arrivo e partenza.')
    return data


def answer(app,payload,session,parser=None):
    text=payload.get('message')
    if not isinstance(text,str) or not text.strip() or len(text)>2000:raise ValueError('Scrivi una richiesta di massimo 2.000 caratteri.')
    if not app.gemini_key and parser is None:
        return {'reply':'Il calendario funziona tramite i suoi comandi. L’assistente AI richiede ancora la nuova chiave Gemini: non riutilizzo quella esposta su GitHub.'}
    data=(parser or interpret)(app.gemini_key,app.gemini_model,text)
    if data['action']=='clarify':return {'reply':str(data.get('domanda') or 'Specifica camera, arrivo e partenza.')[:1500]}
    if app.store is None:raise ArchiveUnavailable('Archivio non ancora collegato.')
    start,end=data.get('check_in'),data.get('check_out')
    state=app.store.state(start,end)
    free=[r for r in state['rooms'] if not any(x['room_id']==r['id'] for x in state['reservations'])]
    if data['action']=='availability':
        names=', '.join(r['name'] for r in free) or 'nessuna camera libera nei dati registrati'
        note='I feed Airbnb leggono i blocchi; verifica comunque i portali. Booking ed Expedia non sono sincronizzati.' if app.store.bridge else 'Booking, Expedia e Airbnb non sono sincronizzati: verifica anche i portali.'
        return {'reply':f'Dal {start} al {end}, nel calendario unico risultano: {names}. {note}'}
    raw=data.get('stanza')
    matches=[r for r in state['rooms'] if isinstance(raw,str) and raw.strip().casefold() in (r['id'].casefold(),r['name'].casefold())]
    if len(matches)!=1:return {'reply':'Indica una camera precisa: balcone-1, balcone-2, finestra-1, finestra-2 oppure tripla-1.'}
    if any(data.get(k) is None for k in ('nome_ospite','prezzo_totale','acconto_versato','numero_ospiti')):
        return {'reply':'Per preparare la prenotazione servono nome, numero ospiti, totale e importo già pagato. Indica esplicitamente 0 se non è stato pagato nulla.'}
    draft={'room_id':matches[0]['id'],'guest':data['nome_ospite'],'check_in':start,'check_out':end,
           'guests':data['numero_ospiti'],'total':data['prezzo_totale'],'paid':data['acconto_versato'],
           'request_id':'direct:ai:'+secrets.token_hex(16)}
    if type(draft['guests']) is not int:raise ValueError('Indica un numero intero di ospiti.')
    # La prova modifica soltanto il modello temporaneo, mai il database reale.
    with app.store.snapshot() as (model,rooms,sources):model.save_direct(draft)
    key=secrets.token_urlsafe(24)
    with app.lock:
        session['drafts']={k:v for k,v in session['drafts'].items() if v['expires']>time.monotonic()}
        if len(session['drafts'])>=5:session['drafts'].clear()
        session['drafts'][key]={'payload':draft,'expires':time.monotonic()+600}
    return {'reply':f"Bozza, ancora non salvata: {draft['guest']}, {matches[0]['name']}, {start} → {end}, {draft['guests']} ospiti. Totale €{draft['total']}, già pagato €{draft['paid']}. Verifica e adegua i portali prima di confermare.", 'draft_id':key}


def confirm(app,payload,session):
    if payload.get('portals_checked') is not True:raise ValueError('Conferma prima il controllo manuale dei portali.')
    with app.lock:draft=session['drafts'].pop(payload.get('draft_id'),None)
    if not draft or draft['expires']<=time.monotonic():raise ValueError('Bozza assente o scaduta: ripeti la richiesta.')
    data={**draft['payload'],'portals_checked':True}
    rid=app.store.save_direct(data)
    return {'reply':'Prenotazione salvata nel calendario unico. Nessuna modifica automatica ai portali.','record_id':rid}
