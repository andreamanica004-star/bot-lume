"""Regole deterministiche: nessuna AI o credenziale in questo modulo."""
from datetime import date
from decimal import Decimal, InvalidOperation
import re
import threading


class BookingError(ValueError):
    pass


class UncertainWrite(BookingError):
    pass


def stay_dates(arrival, departure):
    try:
        if not all(isinstance(s, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', s)
                   for s in (arrival, departure)):
            raise ValueError()
        start, end = date.fromisoformat(arrival), date.fromisoformat(departure)
        if start >= end:
            raise ValueError()
        return start, end
    except (ValueError, TypeError):
        raise BookingError('Servono arrivo e partenza validi, con partenza dopo l’arrivo.') from None


def overlaps(arrival_a, departure_a, arrival_b, departure_b):
    a, b = stay_dates(arrival_a, departure_a)
    c, d = stay_dates(arrival_b, departure_b)
    return a < d and b > c


def authorized(user_id, chat_id, chat_type, owners):
    return chat_type == 'private' and user_id == chat_id and user_id in owners


def amount(value):
    if value is None:
        return None
    try:
        if isinstance(value, bool):
            raise ValueError()
        n = Decimal(str(value))
        if not n.is_finite() or n < 0 or n != n.quantize(Decimal('0.01')):
            raise ValueError()
        return float(n)
    except (InvalidOperation, ValueError, TypeError):
        raise BookingError('Gli importi devono essere positivi o zero, con massimo due decimali.') from None


class BookingService:
    def __init__(self, rooms_table, bookings_table, guest_field='ID PRENOTAZIONE'):
        self.rooms_table, self.bookings_table = rooms_table, bookings_table
        self.guest_field = guest_field
        self.lock = threading.Lock()
        self.uncertain = False

    def rooms(self):
        try:
            records = self.rooms_table.all()
            rooms = {r['id']: r['fields']['NOME STANZA'].strip() for r in records}
            if len(rooms) != 5 or any(not name for name in rooms.values()):
                raise ValueError()
            return rooms
        except Exception:
            raise BookingError('Elenco delle cinque camere non verificabile: operazione interrotta.') from None

    def resolve(self, raw, rooms):
        if not isinstance(raw, str) or not raw.strip():
            raise BookingError('Indica una camera precisa, non solo la tipologia.')
        text = raw.strip().casefold()
        exact = [rid for rid, name in rooms.items() if text in (rid.casefold(), name.casefold())]
        if len(exact) == 1:
            return exact[0]
        number = re.fullmatch(r'(?:(?:camera|stanza|s)\s*)?(\d+)', text)
        if number:
            found = [rid for rid, name in rooms.items()
                     if re.fullmatch(r'(?:(?:camera|stanza|s)\s*)?' + re.escape(number[1]), name.casefold())]
            if len(found) == 1:
                return found[0]
        raise BookingError('Camera non riconosciuta o ambigua. Usa il nome esatto presente in Airtable.')

    def existing(self):
        try:
            records = self.bookings_table.all()
            if not isinstance(records, list):
                raise ValueError()
            return records
        except Exception:
            raise BookingError('Prenotazioni Airtable non leggibili: disponibilità non verificata.') from None

    def occupied(self, records, arrival, departure, rooms):
        used = set()
        for r in records:
            try:
                f = r['fields']
                hit = overlaps(arrival, departure, f['CHECK-IN'], f['CHECK-OUT'])
                if not hit:
                    continue
                linked = f['STANZA']
                if not isinstance(linked, list) or not linked or not set(linked) <= set(rooms):
                    raise ValueError()
                used.update(linked)
            except Exception:
                raise BookingError('Una prenotazione contiene date o camera non verificabili. Controlla Airtable.') from None
        return used

    def availability(self, arrival, departure):
        stay_dates(arrival, departure)
        rooms = self.rooms()
        used = self.occupied(self.existing(), arrival, departure, rooms)
        return [name for rid, name in rooms.items() if rid not in used]

    def prepare(self, data, reference):
        stay_dates(data.get('check_in'), data.get('check_out'))
        rooms = self.rooms()
        room_id = self.resolve(data.get('stanza'), rooms)
        guest = data.get('nome_ospite')
        if not isinstance(guest, str) or not guest.strip() or len(guest) > 160:
            raise BookingError('Manca il nome dell’ospite, oppure è troppo lungo.')
        total, deposit = amount(data.get('prezzo_totale')), amount(data.get('acconto_versato'))
        if total is not None and deposit is not None and deposit > total:
            raise BookingError('L’acconto supera il totale: verifica gli importi.')
        guests = data.get('numero_ospiti')
        if guests is not None and (type(guests) is not int or not 1 <= guests <= 3):
            raise BookingError('Il numero di ospiti deve essere un intero da 1 a 3; verifica anche la capienza della camera.')
        if guests == 3:
            raise BookingError('Per tre ospiti serve prima verificare e configurare l’abbinamento della camera tripla.')
        if room_id in self.occupied(self.existing(), data['check_in'], data['check_out'], rooms):
            raise BookingError('Questa camera è già occupata nelle notti richieste su Airtable.')
        fields = {'STANZA': [room_id], 'CHECK-IN': data['check_in'], 'CHECK-OUT': data['check_out'],
                  self.guest_field: guest.strip(), 'NOTE': '[LUME-CHAT:' + reference + ']'}
        for key, value in [('PREZZO TOTALE', total), ('ACCONTO VERSATO', deposit), ('NUMERO OSPITI', guests)]:
            if value is not None:
                fields[key] = value
        return {'fields': fields, 'room_name': rooms[room_id], 'reference': reference}

    def save(self, draft):
        # Serializza SOLO questo processo. Airtable non offre una transazione globale.
        with self.lock:
            if self.uncertain:
                raise UncertainWrite('Una scrittura precedente ha esito incerto: verifica Airtable prima di riattivare gli inserimenti.')
            rooms, records = self.rooms(), self.existing()
            fields = draft['fields']
            marker = '[LUME-CHAT:' + draft['reference'] + ']'
            if fields.get('NOTE') != marker:
                raise BookingError('Riferimento della bozza non valido.')
            if any(marker in str(r.get('fields', {}).get('NOTE', '')) for r in records):
                raise BookingError('Questa richiesta risulta già registrata: non la reinserisco.')
            if fields['STANZA'][0] in self.occupied(records, fields['CHECK-IN'], fields['CHECK-OUT'], rooms):
                raise BookingError('La camera è stata occupata dopo la preparazione della bozza. Nessun inserimento.')
            try:
                record = self.bookings_table.create(fields)
                if not isinstance(record, dict) or not record.get('id'):
                    raise ValueError()
                return record['id']
            except Exception:
                self.uncertain = True
                raise UncertainWrite('Esito Airtable incerto: non riprovo. Controlla il record prima di un altro inserimento.') from None
