import concurrent.futures
import copy
import unittest
from booking_core import BookingError, BookingService, UncertainWrite, amount, authorized, overlaps, stay_dates
from bot_lume import settings

class Table:
    def __init__(self, records=None):
        self.records, self.calls, self.fail_read, self.fail_write = records or [], 0, False, False
    def all(self):
        if self.fail_read: raise RuntimeError('private token')
        return copy.deepcopy(self.records)
    def create(self, fields):
        self.calls += 1
        if self.fail_write: raise TimeoutError('secret token')
        row={'id':'new'+str(self.calls),'fields':copy.deepcopy(fields)}
        self.records.append(row)
        return row

class Tests(unittest.TestCase):
    def setUp(self):
        self.rooms=Table([{'id':'rec'+str(i),'fields':{'NOME STANZA':'Stanza '+str(i)}} for i in range(1,6)])
        self.bookings=Table()
        self.s=BookingService(self.rooms,self.bookings)
        self.data={'stanza':'camera 1','check_in':'2027-01-12','check_out':'2027-01-15','nome_ospite':'Ospite test','prezzo_totale':200,'acconto_versato':50,'numero_ospiti':2}
    def row(self,start='2027-01-12',end='2027-01-15',room='rec1'):
        return {'id':'existing','fields':{'STANZA':[room],'CHECK-IN':start,'CHECK-OUT':end}}
    def test_adjacent_checkout_not_occupied(self):
        self.assertFalse(overlaps('2027-01-12','2027-01-15','2027-01-15','2027-01-16'))
    def test_same_night_conflicts(self):
        self.assertTrue(overlaps('2027-01-12','2027-01-15','2027-01-14','2027-01-16'))
    def test_containment_conflicts(self):
        self.assertTrue(overlaps('2027-01-12','2027-01-15','2027-01-13','2027-01-14'))
    def test_invalid_or_zero_nights(self):
        for start,end in [('2027-01-12','2027-01-12'),('2027-02-29','2027-03-01'),('12/01/2027','2027-01-15'),('2027-02-01','2027-01-01')]:
            with self.assertRaises(BookingError): stay_dates(start,end)
    def test_owner_private_only(self):
        self.assertTrue(authorized(123,123,'private',{123}))
        for args in [(999,999,'private'),(123,-1,'group'),(123,999,'private')]:
            self.assertFalse(authorized(*args,{123}))
    def test_missing_config_fails_closed(self):
        with self.assertRaises(ValueError): settings({})
    def test_no_owner_auto_enrolment(self):
        env=dict.fromkeys(['TELEGRAM_TOKEN','AIRTABLE_TOKEN','AIRTABLE_BASE_ID','GEMINI_KEY'],'test')
        for value in ['', 'first_user','0','-1','1,']:
            with self.assertRaises(ValueError): settings({**env,'TELEGRAM_OWNER_IDS':value})
        self.assertFalse(settings({**env,'TELEGRAM_OWNER_IDS':'123'})['writes'])
    def test_unknown_room_not_guessed(self):
        with self.assertRaises(BookingError): self.s.prepare({**self.data,'stanza':'matrimoniale'},'a')
        self.assertEqual(self.bookings.calls,0)
    def test_does_not_match_one_to_eleven(self):
        self.assertEqual(self.s.resolve('1',{'a':'Stanza 11','b':'Stanza 1'}),'b')
    def test_uncertain_inventory_is_not_free(self):
        self.rooms.fail_read=True
        with self.assertRaisesRegex(BookingError,'non verificabile'): self.s.availability('2027-01-12','2027-01-15')
    def test_airtable_read_failure_stops_write(self):
        self.bookings.fail_read=True
        with self.assertRaises(BookingError): self.s.prepare(self.data,'a')
        self.assertEqual(self.bookings.calls,0)
    def test_malformed_existing_stay_stops_check(self):
        self.bookings.records=[{'fields':{'STANZA':['rec1']}}]
        with self.assertRaises(BookingError): self.s.availability('2027-01-12','2027-01-15')
    def test_unknown_linked_room_stops_check(self):
        self.bookings.records=[self.row(room='unknown')]
        with self.assertRaises(BookingError): self.s.prepare(self.data,'a')
    def test_local_conflict_rejected(self):
        self.bookings.records=[self.row()]
        with self.assertRaises(BookingError): self.s.prepare(self.data,'a')
        self.assertEqual(self.bookings.calls,0)
    def test_checkout_day_can_be_reused(self):
        self.bookings.records=[self.row(end='2027-01-12',start='2027-01-10')]
        draft=self.s.prepare(self.data,'a')
        self.assertEqual(self.bookings.calls,0)
        self.s.save(draft)
        self.assertEqual(self.bookings.calls,1)
    def test_confirmation_rechecks_conflicts(self):
        draft=self.s.prepare(self.data,'a')
        self.bookings.records.append(self.row())
        with self.assertRaises(BookingError): self.s.save(draft)
        self.assertEqual(self.bookings.calls,0)
    def test_duplicate_reference_not_reinserted(self):
        draft=self.s.prepare(self.data,'a')
        self.s.save(draft)
        with self.assertRaisesRegex(BookingError,'già registrata'): self.s.save(draft)
        self.assertEqual(self.bookings.calls,1)
    def test_timeout_not_retried_or_silently_downgraded(self):
        draft=self.s.prepare(self.data,'a')
        self.bookings.fail_write=True
        with self.assertRaises(UncertainWrite) as ctx: self.s.save(draft)
        self.assertNotIn('secret',str(ctx.exception))
        with self.assertRaises(UncertainWrite): self.s.save(draft)
        self.assertEqual(self.bookings.calls,1)
    def test_racing_confirmations_in_one_process(self):
        drafts=[self.s.prepare(self.data,str(i)) for i in range(2)]
        def save(d):
            try: return self.s.save(d)
            except BookingError: return 'blocked'
        with concurrent.futures.ThreadPoolExecutor(2) as pool: results=list(pool.map(save,drafts))
        self.assertEqual(results.count('blocked'),1)
        self.assertEqual(self.bookings.calls,1)
    def test_invalid_money(self):
        for value in [True,-1,'NaN','Infinity','12.345']:
            with self.assertRaises(BookingError): amount(value)
        self.assertIsNone(amount(None))
    def test_payment_not_inferred(self):
        draft=self.s.prepare({**self.data,'prezzo_totale':None,'acconto_versato':None},'a')
        self.assertNotIn('PREZZO TOTALE',draft['fields'])
        self.assertNotIn('ACCONTO VERSATO',draft['fields'])
    def test_deposit_greater_than_total_rejected(self):
        with self.assertRaises(BookingError): self.s.prepare({**self.data,'acconto_versato':201},'a')
    def test_guest_required_not_dropped(self):
        with self.assertRaises(BookingError): self.s.prepare({**self.data,'nome_ospite':''},'a')
        self.assertEqual(self.bookings.calls,0)
    def test_three_guests_require_verified_triple_mapping(self):
        with self.assertRaisesRegex(BookingError, 'camera tripla'):
            self.s.prepare({**self.data, 'numero_ospiti': 3}, 'a')
        self.assertEqual(self.bookings.calls, 0)
    def test_bad_guest_count(self):
        for value in [0,4,True,1.5]:
            with self.assertRaises(BookingError): self.s.prepare({**self.data,'numero_ospiti':value},'a')

if __name__=='__main__': unittest.main()
