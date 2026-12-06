LUMÈ — APP PRIVATA CON CALENDARIO UNICO

AVVIO
Render mantiene il comando python bot_lume.py per compatibilità con il servizio esistente.
Quel file avvia l’app web. Non avvia Telegram, non legge messaggi e non risponde ai clienti.
Installabile come PWA su telefono e computer; non richiede pubblicazione negli app store.
L’icona può essere installata dal browser, ma i dati richiedono la password del titolare.
Non è una distribuzione riservata di un file APK/IPA: è un’app web con accesso protetto.

UNICO ARCHIVIO
Base Airtable gestionale b&b, tabelle LUME_CAMERE e LUME_PRENOTAZIONI.
Cinque camere logiche: balcone-1, balcone-2, finestra-1, finestra-2, tripla-1.
La corrispondenza con i vecchi numeri porta resta da verificare; non è stata inventata.
Calendario e assistente usano lo stesso servizio CalendarStore e gli stessi record Airtable.
SQLite viene creato soltanto in una cartella temporanea, per calcolare e validare i conflitti;
non è una seconda copia operativa e non conserva prenotazioni dopo la richiesta.
Le vecchie otto tabelle e le automazioni sono conservate, senza collegarle al nuovo archivio.
Il vecchio Google Calendar non alimenta il calendario unico: evita i rientri dei blocchi
Not available come soggiorni reali. Un’eventuale vista Google futura dovrà essere unidirezionale.

SICUREZZA
Chiavi solo nelle variabili protette Render, mai nel browser, nel manifest o nel codice.
Password verificata tramite hash PBKDF2 con sale e 310.000 iterazioni; sessione 12 ore,
cookie HttpOnly/SameSite Strict/Secure su HTTPS; CSRF, controllo Host/Origin e limite tentativi.
Nessun dato degli ospiti, messaggio, token o risposta API viene memorizzato nel service worker.
Nessuna disponibilità operativa offline: il calendario viene nascosto quando manca la rete.
Le sessioni e le bozze non sopravvivono ai riavvii: richiedono nuovo accesso/nuova bozza.
Accesso MVP con una password condivisa dalle sole persone autorizzate; non ci sono ancora
utenti nominativi o livelli di accesso per familiari/collaboratori.
La chiave Airtable pubblicata nel vecchio codice è stata rigenerata dal titolare.
Le altre vecchie chiavi esposte (Telegram e Gemini) non sono usate dalla nuova app.
Devono essere revocate nei rispettivi account: il cambio del codice non le revoca.

PRENOTAZIONI
Intervalli a notti: arrivo incluso e partenza esclusa. Capienze 2/2/2/2/3.
Riferimenti stabili e controllo duplicati; verifica delle sovrapposizioni subito prima del salvataggio.
Un solo tentativo dopo il POST: un esito incerto blocca ulteriori scritture nel processo.
Modifiche e cancellazioni richiedono la revisione corrente; lo storico resta conservato.
Il lock protegge un solo processo Render. Airtable non offre qui vincoli transazionali globali:
non avviare altre istanze e non scrivere contemporaneamente attraverso script o altre app.
Per garanzie transazionali fra più istanze/server occorre un database SQL condiviso.
Le modifiche dirette nelle tabelle possono bypassare le regole del gestionale.
Totale ospite, già pagato e accredito previsto rimangono distinti; dati mancanti non diventano zero.
La conferma manuale sui portali è obbligatoria nell’interfaccia prima di un nuovo soggiorno.

ASSISTENTE
Usa Gemini soltanto se è configurata una nuova chiave GEMINI_KEY.
Il modello estrae dati JSON: non dispone di strumenti che scrivono direttamente.
Disponibilità calcolate dal servizio; prenotazioni preparate come bozze, con conferma esplicita.
La disponibilità viene ricontrollata alla conferma. Nessuna risposta automatica agli ospiti.
Le richieste inviate all’assistente vengono trasmesse all’API Gemini configurata dal titolare.
Se la chiave manca, calendario e moduli restano disponibili; l’assistente spiega che non è attivo.

CONNETTIVITÀ E LIMITI
Booking, Expedia e Airbnb NON sono sincronizzati automaticamente.
Il calendario contiene solo i record migrati/verificati e quelli successivamente registrati nell’app.
Non è una prova che le altre date siano libere sui portali; nessuna scrittura OTA è implementata.
La migrazione iniziale include 10 blocchi privati, una prenotazione Expedia attiva e una cancellata.
Le prenotazioni future Booking restano da riconciliare: non sono state inventate né importate
le 50 righe Airbnb Not available, 49 delle quali hanno arrivo uguale alla partenza.
Render Free può addormentarsi e richiedere un’attesa alla riapertura; non è un servizio garantito 24/7.
Il nuovo servizio HTTP viene risvegliato aprendo l’app: non c’è un bot in polling da mantenere vivo.
Le quote Airtable/Gemini/Render dipendono dai rispettivi piani. Nessun piano a pagamento acquistato.

VARIABILI
LUME_WEB_AUTH: JSON con salt e hash, non password in chiaro.
PUBLIC_BASE_URL: origine HTTPS esatta.
AIRTABLE_TOKEN: token nuovo con data.records:read e data.records:write sulla sola base necessaria.
AIRTABLE_BASE_ID, AIRTABLE_ROOMS_TABLE, AIRTABLE_BOOKINGS_TABLE: riferimenti delle tabelle pulite.
ENABLE_BOOKING_WRITES: false durante la preparazione, true solo dopo collaudo.
GEMINI_KEY facoltativa; GEMINI_MODEL iniziale gemini-3.6-flash.
PORT è assegnata da Render. Python verificato: 3.12.13.

COLLAUDO
python -m unittest discover -s tests -v
Le prove automatiche usano record e risposte simulate, senza scritture di prova sui dati reali.
Il collaudo live verifica la lettura delle cinque camere e dei blocchi migrati con la chiave nuova.
Prima di un futuro prodotto SaaS servono utenti, tenant separati, audit e database transazionale.

AGGIORNAMENTO CALENDAR / AIRTABLE — 6 DICEMBRE
Airtable resta l'archivio unico. LUME_AIRBNB_FEEDS contiene i cinque link ufficiali
recuperati dai calendari Google originali (account andreamanica004@gmail.com).
Le vecchie tabelle sincronizzate erano ferme a settembre: non vengono usate per vendere.
Il server legge direttamente le stesse sorgenti Airbnb e riconcilia soltanto i blocchi nuovi
nell'archivio canonico. Nessun nome, importo, pagamento o numero ospiti viene inventato.
I riferimenti includono annuncio e hash dell'UID: una rilettura non duplica i record.
I blocchi già coperti dalla stessa camera nell'archivio non vengono reimportati.
La lettura avviene quando si consulta app/calendario, con cache di cinque minuti;
Render Free non offre polling continuo a servizio inattivo. Nessuna nuova spesa.
Una rimozione dal feed conserva il blocco da verificare. Se cambiano le date si conserva
l'intervallo prudenziale unito, fino al controllo umano. CANCELLED esplicito annulla
soltanto il record della stessa sorgente. Errori non diventano disponibilità libera.
Un salvataggio incerto ferma le successive scritture, come per i soggiorni diretti.

Google Calendar si sottoscrive al feed riservato /calendar/<chiave>/lume.ics.
Il link compare solo dopo login, nella pagina Connessioni; la chiave è in Render.
Il feed mostra esclusivamente camera e notti occupate, senza ospiti, importi o contatti.
È una vista in lettura: le modifiche si fanno dall'app/Airtable, non da Google Calendar.
Google decide quando aggiornare le sottoscrizioni. Non riconnettere questa vista come
sorgente Airbnb/Airtable: si evita ogni ciclo. I feed dei portali restano ingressi distinti.
Gli annunci Airbnb restano sospesi come richiesto; non vengono ripubblicati.
Questo schema non legge né aggiorna automaticamente Booking o Expedia: controllo manuale.
GEMINI_MODEL configurato su Render: gemini-3.5-flash-lite, dopo timeout della versione iniziale.
