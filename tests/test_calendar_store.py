import copy
import concurrent.futures
import unittest
from calendar_store import CalendarStore, ArchiveUnavailable
from calendar_engine import Conflict

class Table:
    def __init__(self,records=None):self.rows=records or [];self.calls=0;self.fail=False
    def all(self):return copy.deepcopy(self.rows)
    def create(self,fields):
        self.calls+=1
        if self.fail:raise TimeoutError('secret token')
        r={'id':'new'+str(self.calls),'fields':copy.deepcopy(fields)};self.rows.append(r);return r
    def update(self,rid,fields):
        self.calls+=1
        if self.fail:raise TimeoutError('secret token')
        r=next(r for r in self.rows if r['id']==rid);r['fields'].update(copy.deepcopy(fields));return copy.deepcopy(r)

class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.rooms=Table([{'id':'rec-'+code,'fields':{'CODICE':code,'NOME STANZA':code,'TIPOLOGIA':typ,'CAPIENZA MAX':cap}} for code,typ,cap in [('balcone-1','balcone',2),('balcone-2','balcone',2),('finestra-1','finestra',2),('finestra-2','finestra',2),('tripla-1','tripla',3)]])
        self.rows=Table();self.store=CalendarStore(self.rooms,self.rows,writes=True)
        self.payload={'room_id':'balcone-1','guest':'Ospite test','check_in':'2027-01-12','check_out':'2027-01-15','guests':2,'total':'200','paid':'0','request_id':'direct:test:00000000001','portals_checked':True}
    def row(self,ref='expedia:123',room=None,typ='balcone',status='confirmed'):
        f={'RIFERIMENTO UNIVOCO':ref,'TIPOLOGIA':typ,'CHECK-IN':'2027-01-12','CHECK-OUT':'2027-01-15','CANALE':'expedia','STATO':status,'TIPO':'reservation','REVISIONE':1}
        if room:f['STANZA']=['rec-'+room]
        return {'id':ref.replace(':',''),'fields':f}
    def test_exact_five_rooms(self):
        s=self.store.state('2027-01-12','2027-01-16');self.assertEqual(len(s['rooms']),5)
        self.assertEqual(len(s['reservations']),0)
        self.rooms.rows.append(copy.deepcopy(self.rooms.rows[0]))
        with self.assertRaises(ArchiveUnavailable):self.store.state('2027-01-12','2027-01-16')
    def test_shared_source_not_an_independent_calendar(self):
        other=CalendarStore(self.rooms,self.rows)
        self.store.save_direct(self.payload)
        self.assertEqual(len(other.state('2027-01-12','2027-01-16')['reservations']),1)
    def test_pool_booking_consumes_only_one_of_two(self):
        self.rows.rows=[self.row()]
        s=self.store.state('2027-01-12','2027-01-13')
        self.assertEqual(next(x for x in s['inventory'] if x['type_id']=='balcone')['remaining'],1)
    def test_two_pool_bookings_block_a_third(self):
        self.rows.rows=[self.row('expedia:1'),self.row('booking:2')]
        with self.assertRaises(Conflict):self.store.save_direct(self.payload)
        self.assertEqual(self.rows.calls,0)
    def test_checkout_is_reusable(self):
        self.rows.rows=[self.row(room='balcone-1')]
        p={**self.payload,'check_in':'2027-01-15','check_out':'2027-01-16'}
        self.store.save_direct(p);self.assertEqual(self.rows.calls,1)
    def test_duplicate_confirmation_idempotent(self):
        a=self.store.save_direct(self.payload);b=self.store.save_direct(self.payload)
        self.assertEqual(a,b);self.assertEqual(self.rows.calls,1)
    def test_same_reference_different_payload_rejected(self):
        self.store.save_direct(self.payload)
        with self.assertRaises(Conflict):self.store.save_direct({**self.payload,'guest':'Altro'})
        self.assertEqual(self.rows.calls,1)
    def test_racing_same_room_only_one_saved(self):
        def save(i):
            try:return self.store.save_direct({**self.payload,'request_id':'direct:test:'+str(i)*20})
            except Conflict:return 'blocked'
        with concurrent.futures.ThreadPoolExecutor(2) as pool:r=list(pool.map(save,[1,2]))
        self.assertEqual(r.count('blocked'),1);self.assertEqual(self.rows.calls,1)
    def test_no_write_without_portal_acknowledgement(self):
        with self.assertRaises(ValueError):self.store.save_direct({**self.payload,'portals_checked':False})
        self.assertEqual(self.rows.calls,0)
    def test_disabled_writes(self):
        self.store.writes=False
        with self.assertRaises(ValueError):self.store.save_direct(self.payload)
        self.assertEqual(self.rows.calls,0)
    def test_uncertain_write_not_retried(self):
        self.rows.fail=True
        with self.assertRaises(ArchiveUnavailable):self.store.save_direct(self.payload)
        with self.assertRaises(ArchiveUnavailable):self.store.save_direct(self.payload)
        self.assertEqual(self.rows.calls,1)
    def test_malformed_record_does_not_make_rooms_free(self):
        self.rows.rows=[self.row()];self.rows.rows[0]['fields']['CHECK-OUT']='2027-01-12'
        with self.assertRaises(ArchiveUnavailable):self.store.state('2027-01-12','2027-01-15')
    def test_duplicate_source_reference_stops_read(self):
        self.rows.rows=[self.row(),self.row()]
        with self.assertRaises(ArchiveUnavailable):self.store.state('2027-01-12','2027-01-15')
    def test_cancelled_source_releases_inventory(self):
        self.rows.rows=[self.row(status='cancelled')]
        s=self.store.state('2027-01-12','2027-01-13')
        self.assertEqual(next(x for x in s['inventory'] if x['type_id']=='balcone')['remaining'],2)
    def test_payment_not_inferred_for_external_booking(self):
        self.rows.rows=[self.row()]
        r=self.store.state('2027-01-12','2027-01-15')['reservations'][0]
        self.assertIsNone(r['paid_cents']);self.assertIsNone(r['total_cents'])
    def test_revision_prevents_stale_edit_and_cancel(self):
        rid=self.store.save_direct(self.payload)
        self.store.save_direct({**self.payload,'guest':'Modificato','revision':1},rid)
        with self.assertRaises(Conflict):self.store.cancel_direct(rid,1)
        self.store.cancel_direct(rid,2)
        self.assertEqual(self.store.state('2027-01-12','2027-01-15')['reservations'],[])
    def test_tripla_capacity_verified_from_canonical_rooms(self):
        self.store.save_direct({**self.payload,'room_id':'tripla-1','guests':3})
        with self.assertRaises(ValueError):self.store.save_direct({**self.payload,'guests':3})
    def test_ai_cannot_guess_paid_amount(self):
        with self.assertRaises(ValueError):self.store.save_direct({**self.payload,'paid':None})
        self.assertEqual(self.rows.calls,0)

if __name__=='__main__':unittest.main()
