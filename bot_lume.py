import os
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler

class SimpleHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot Lume is running!")

def run_server():
    port = int(os.environ.get("PORT", 8080))
    server = HTTPServer(("0.0.0.0", port), SimpleHandler)
    server.serve_forever()

threading.Thread(target=run_server, daemon=True).start()

import os
import json
import re
from telegram import Update
from telegram.ext import ApplicationBuilder, CommandHandler, MessageHandler, filters, ContextTypes
from pyairtable import Api
from google import genai
from google.genai import types

# Credenziali
TELEGRAM_TOKEN = "8931426362:AAFXVvWu1pzSx7vhGOCCuQ5GDvWjQ_PfTE4"
AIRTABLE_TOKEN = "patvRdiT61x0qACDE.0fe82bea39ae7271a96347dddb03798b90efc3b22297cc21dc98a73483946db6"
BASE_ID = "appYInLFTdPTs2Zxy"
GEMINI_KEY = "AQ.Ab8RN6I7n0Zk_NErGpEzOWHu24umXmSsMM0HlngMhtcrws5r1g"

airtable = Api(AIRTABLE_TOKEN)
table_prenotazioni = airtable.table(BASE_ID, "PRENOTAZIONI")
table_camere = airtable.table(BASE_ID, "CAMERE")
client = genai.Client(api_key=GEMINI_KEY)

def get_rooms_map():
    """Recupera la mappatura flessibile delle camere."""
    try:
        camere_records = table_camere.all()
        rooms = {}
        for r in camere_records:
            fields = r.get("fields", {})
            rec_id = r["id"]
            for val in fields.values():
                if isinstance(val, str):
                    clean_val = val.lower().strip()
                    rooms[clean_val] = rec_id
                    # Estrae eventuali cifre (es. 'stanza 1' -> '1')
                    digits = re.findall(r'\d+', clean_val)
                    for d in digits:
                        rooms[d] = rec_id
                        rooms[f"s{d}"] = rec_id
                        rooms[f"camera {d}"] = rec_id
                        rooms[f"stanza {d}"] = rec_id
        return rooms
    except Exception:
        return {}

def resolve_room_id(raw_room: str):
    """Riconosce la stanza anche in caso di refusi o formati diversi."""
    if not raw_room:
        return None
    rooms_map = get_rooms_map()
    clean = str(raw_room).lower().strip()
    
    if clean in rooms_map:
        return rooms_map[clean]
    
    digits = re.findall(r'\d+', clean)
    if digits and digits[0] in rooms_map:
        return rooms_map[digits[0]]
        
    for k, v in rooms_map.items():
        if k in clean or clean in k:
            return v
    return None

def check_availability(check_in: str, check_out: str) -> str:
    """Verifica le stanze libere tra due date (YYYY-MM-DD)."""
    formula = f"NOT(OR({{CHECK-OUT}} <= '{check_in}', {{CHECK-IN}} >= '{check_out}'))"
    try:
        records = table_prenotazioni.all(formula=formula)
        stanze_occupate = set()
        for r in records:
            stanza_val = r.get("fields", {}).get("STANZA")
            if isinstance(stanza_val, list):
                for s in stanza_val:
                    stanze_occupate.add(str(s).strip())
            elif stanza_val:
                stanze_occupate.add(str(stanza_val).strip())

        try:
            camere_records = table_camere.all()
            tutte_le_camere = {r["id"]: r.get("fields", {}).get("NOME STANZA", "Stanza") for r in camere_records}
        except Exception:
            tutte_le_camere = {}

        stanze_libere = []
        if tutte_le_camere:
            for rec_id, nome in tutte_le_camere.items():
                if rec_id not in stanze_occupate:
                    stanze_libere.append(nome)
        else:
            default_rooms = ["Stanza 1", "Stanza 2", "Stanza 3", "Stanza 4", "Stanza 5"]
            stanze_libere = [s for s in default_rooms if s.lower() not in [str(x).lower() for x in stanze_occupate]]

        return json.dumps({
            "check_in": check_in,
            "check_out": check_out,
            "stanze_libere": stanze_libere
        })
    except Exception as e:
        return json.dumps({"error": str(e)})

def create_booking(
    stanza: str, 
    check_in: str, 
    check_out: str, 
    nome_ospite: str, 
    prezzo_totale: float = None, 
    acconto_versato: float = None, 
    numero_ospiti: int = None,
    note: str = None
) -> str:
    """Crea una nuova prenotazione con tolleranza d'errore e mappatura elastica."""
    stanza_id = resolve_room_id(stanza)
    stanza_value = [stanza_id] if stanza_id else ([stanza] if isinstance(stanza, str) else stanza)

    fields = {
        "STANZA": stanza_value,
        "CHECK-IN": check_in,
        "CHECK-OUT": check_out
    }

    if prezzo_totale is not None:
        try:
            fields["PREZZO TOTALE"] = float(prezzo_totale)
        except Exception:
            pass
    if acconto_versato is not None:
        try:
            fields["ACCONTO VERSATO"] = float(acconto_versato)
        except Exception:
            pass
    if numero_ospiti is not None:
        try:
            fields["NUMERO OSPITI"] = int(numero_ospiti)
        except Exception:
            pass
            
    note_complete = []
    if note:
        note_complete.append(str(note))
    if not stanza_id:
        note_complete.append(f"Stanza richiesta: {stanza}")
    if note_complete:
        fields["NOTE"] = " | ".join(note_complete)

    # 1. Prova con nome in ID PRENOTAZIONE
    try:
        payload = fields.copy()
        payload["ID PRENOTAZIONE"] = str(nome_ospite)
        record = table_prenotazioni.create(payload)
        return json.dumps({"status": "success", "record_id": record["id"], "dati": payload})
    except Exception:
        pass

    # 2. Prova senza ID PRENOTAZIONE (se formula)
    try:
        record = table_prenotazioni.create(fields)
        return json.dumps({"status": "success", "record_id": record["id"], "dati": fields})
    except Exception:
        pass

    # 3. Fallback essenziale (solo date e stanza)
    try:
        minimal_fields = {
            "STANZA": stanza_value,
            "CHECK-IN": check_in,
            "CHECK-OUT": check_out
        }
        record = table_prenotazioni.create(minimal_fields)
        return json.dumps({"status": "success", "record_id": record["id"], "dati": minimal_fields})
    except Exception as e:
        return json.dumps({"error": f"Errore scrittura Airtable: {str(e)}"})

SYSTEM_PROMPT = (
    "Sei l'assistente operativo del B&B Lumè. Oggi è l'anno 2026. "
    "Il tuo compito è comprendere le richieste del gestore anche se scritte in modo informale, abbreviato o con refusi. "
    "Regole di interpretazione: "
    "- Stanze: 'la 1', 'camera 2', 'stz 3', 'prima stanza' -> converti nel riferimento corretto. "
    "- Pagamenti: 'anticipo', 'caparra', 'lasciato x€' -> acconto_versato; 'totale', 'costo', 'prezzo' -> prezzo_totale. "
    "- Date: deduci sempre l'anno 2026 e trasforma in YYYY-MM-DD. "
    "- Usa check_availability per controllare le date libere. "
    "- Usa create_booking per registrare le prenotazioni."
)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("👋 Ciao! Sono l'assistente del B&B Lumè. Scrivimi pure in modo informale per disponibilità e prenotazioni!")

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_text = update.message.text
    try:
        response = client.models.generate_content(
            model='gemini-3.6-flash',
            contents=user_text,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                tools=[check_availability, create_booking],
                temperature=0.2,
            ),
        )
        await update.message.reply_text(response.text)
    except Exception as e:
        await update.message.reply_text(f"Errore: {e}")

if __name__ == "__main__":
    app = ApplicationBuilder().token(TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    print("Bot avviato e in ascolto...")
    app.run_polling()
