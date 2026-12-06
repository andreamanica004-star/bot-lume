LUMÈ — REVISIONE DEL BOT TELEGRAM (6 dicembre 2026)

STATO
Copia locale separata del repository andreamanica004-star/bot-lume.
Branch: codex/sicurezza-prenotazioni. Nessun push, deploy o intervento sui dati reali.
Il gestionale locale in outputs/gestionale-lume resta separato; nessun database è stato unito.
Non usare due archivi indipendenti come fonti della disponibilità senza riconciliazione.

PROBLEMI CONFERMATI NELL’ORIGINALE
- Tre credenziali hardcoded nel repository pubblico; considerate esposte.
- Nessuna verifica dell’identità Telegram del titolare.
- create_booking non verifica disponibilità e può tentare fino a tre creazioni.
  Un timeout dopo una scrittura riuscita può quindi generare doppioni.
- Il fallback può scartare nome ospite, importi e altri campi senza segnalarlo.
- Le camere possono essere indovinate per sottostringa e gli errori di lettura
  possono diventare cinque camere apparentemente libere.
- Il prompt forza l’anno 2026.
- NESSUN collegamento reale ai calendari OTA è presente.
- Il controllo disponibilità già usa correttamente l’intervallo di notti [arrivo, partenza).

CORREZIONI PREPARATE
- Chiavi solo da variabili d’ambiente; .env ignorato da Git.
- Lista esplicita di ID Telegram autorizzati, solo chat private.
- Gemini estrae dati JSON: non dispone di strumenti che scrivono nel database.
- Bozza leggibile, scadenza 10 minuti, conferma manuale /conferma_portali.
- Scritture disattivate per impostazione iniziale (ENABLE_BOOKING_WRITES=false).
- La conferma significa che il titolare ha verificato e adeguato i portali manualmente.
  Il bot non effettua né attesta questo controllo.
- Date/importi/camera validati; niente abbinamenti arbitrari per tipologia.
- Nome ospite obbligatorio e nessun fallback che elimini campi.
- Controllo Airtable ripetuto subito prima della creazione.
- Riferimento Telegram conservato nelle NOTE per riconoscere una richiesta ripetuta.
- Un solo tentativo di POST. Se l’esito è incerto, blocco delle ulteriori scritture
  nel processo. Verificare Airtable prima del riavvio: il blocco non è persistente.
- Nessun dettaglio di eccezioni/token inviato a Telegram o scritto nei log applicativi.
- Server HTTP avviato soltanto eseguendo il programma, non all’importazione.

LIMITI CHE RESTANO
Non è un channel manager e non garantisce assenza di overbooking sui portali.
La disponibilità consultata è soltanto quella registrata in Airtable.
Airtable non offre qui una transazione tra verifica e inserimento: il blocco protegge
un solo processo del bot, non modifiche contemporanee manuali o da altre app.
Una richiesta ripetuta con un nuovo ID non è lo stesso riferimento Telegram;
la sovrapposizione blocca la medesima camera, ma non dimostra l’unicità di un soggiorno
su un’altra camera. Occorre una futura riconciliazione per canale/ID prenotazione.
Non cancelliamo automaticamente soggiorni Airtable: lo schema degli stati va verificato.
La capienza specifica delle singole camere va configurata prima del deploy operativo;
per ora si accettano 1–2 ospiti. Le richieste per tre ospiti vengono fermate
finché non è verificato e configurato l’abbinamento della camera tripla.
Il testo NLP deve contenere i dati: non è implementato un dialogo persistente a più turni.
La conferma è in memoria e si perde al riavvio (serve creare una nuova bozza).

PRIMA DI PUBBLICARE
1. Rendere privato il repository è utile, ma NON revoca le chiavi già pubbliche.
2. Revocare e rigenerare token Telegram (BotFather), Airtable e Gemini nei rispettivi
   account. Non riutilizzare i valori presenti nella cronologia Git.
   Non inserirli in chat e non copiarli nei file del progetto.
3. Inserire le NUOVE chiavi in Render Environment insieme a AIRTABLE_BASE_ID e
   TELEGRAM_OWNER_IDS (ID numerico del titolare verificato, mai il primo utente che scrive).
4. Verificare lo schema Airtable: CAMERE contiene cinque record e NOME STANZA univoco;
   PRENOTAZIONI contiene STANZA (collegamento a CAMERE), CHECK-IN, CHECK-OUT, NOTE,
   PREZZO TOTALE, ACCONTO VERSATO, NUMERO OSPITI e un campo testo per il nome ospite.
   Se ID PRENOTAZIONE è una formula, indicare un VERO campo testo in AIRTABLE_GUEST_FIELD.
   Non cambiare schema o creare record di prova nel database reale senza un collaudo separato.
5. Collaudare con base di prova e credenziali limitate alla base necessaria.
6. Su Render: Python 3.12, build pip install -r requirements.txt,
   start python bot_lume.py, singola istanza. Endpoint /healthz.
   Un bot con lo stesso token non va avviato contemporaneamente anche sul Mac.
7. Solo dopo schema e collaudo, attivare ENABLE_BOOKING_WRITES=true.
8. Promuovere il branch soltanto dopo questi passaggi: main attiva l’auto-deploy.

HOSTING
Il mini-server HTTP soddisfa il requisito di porta, non impedisce lo spin-down.
Render Free può addormentarsi dopo 15 minuti senza traffico in entrata.
Il polling verso Telegram è traffico in uscita e non equivale a una richiesta HTTP in entrata.
Un ping non è una garanzia di servizio e non sostituisce un host affidabile.
Non è stato configurato un monitor esterno né acquistato un piano.
Per il futuro valutare webhook Telegram HTTPS (con controllo secret_token), database
transazionale unico e servizio adatto all’uso continuativo. Non migrare ora solo per moda.

DIREZIONE PROPOSTA
Riutilizzare Telegram come interfaccia del titolare; tenere separata l’AI dalle regole.
Scegliere una sola fonte principale delle prenotazioni dopo aver riconciliato Airtable
con i dati del gestionale locale e dei portali. Nessuna migrazione automatica eseguita.
La futura versione SaaS richiederà tenant separati, autorizzazioni per struttura,
audit, backup, code transazionali e connettività OTA autorizzata.

VERIFICA LOCALE
python -m unittest discover -s tests -v
Le prove usano record e risposte simulate, senza consumare API o scrivere su Airtable.
Non provano che Render, Telegram, Gemini e lo schema Airtable reali siano operativi.
