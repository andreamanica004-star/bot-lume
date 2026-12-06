import copy
import unittest
from calendar_bridge import CalendarBridge,parse_calendar,calendar_bytes
from calendar_store import EXPECTED,ArchiveUnavailable
from calendar_engine import Conflict
import test_calendar_store as fixtures

def ics(uid='one',start='20270112',end='20270115',status='CONFIRMED'):
    return '\r\n'.join(['BEGIN:VCALENDAR','VERSION:2.0','BEGIN:VEVENT','UID:'+uid,
        'DTSTART;VALUE=DATE:'+start,'DTEND;VALUE=DATE:'+end,'STATUS:'+status,
        'SUMMARY:Reserved','END:VEVENT','END:VCALENDAR',''])

EMPTY='BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n'

class BridgeTests(unittest.TestCase):
    def setUp(self):
        f=fixtures.CalendarTests('test_exact_five_rooms');f.setUp()
        self.store=f.store;self.rows=f.rows;self.payload=f.payload
        self.feeds=[{'room_id':room,'listing_id':str(i),'url':f'https://www.airbnb.it/calendar/ical/{i}.ics?t=private-test'} for i,room in enumerate(EXPECTED,1)]
        self.content={f['url']:EMPTY for f in self.feeds}
        self.content[self.feeds[0]['url']]=ics()
        self.bridge=CalendarBridge(self.store,self.feeds,lambda url:self.content[url])
        self.store.bridge=self.bridge
    def state(self):return self.store.state('2027-01-12','2027-01-16')
    def test_reads_real_intervals_and_import_is_idempotent(self):
        s=self.state();self.assertEqual(len(s['reservations']),1)
        self.assertEqual(s['reservations'][0]['check_out'],'2027-01-15')
        self.bridge.refresh(force=True);self.assertEqual(self.rows.calls,1)
        r=self.rows.rows[0]['fields'];self.assertNotIn('ACCONTO VERSATO',r);self.assertNotIn('NUMERO OSPITI',r)
    def test_shared_uid_in_different_rooms_is_not_merged(self):
        self.content[self.feeds[1]['url']]=ics()
        self.assertEqual(len(self.state()['reservations']),2)
    def test_existing_private_block_echo_does_not_duplicate(self):
        self.store.bridge=None;self.store.save_direct(self.payload);self.store.bridge=self.bridge
        self.assertEqual(len(self.state()['reservations']),1);self.assertEqual(self.rows.calls,1)
    def test_missing_event_does_not_release_room(self):
        self.state();self.content[self.feeds[0]['url']]=EMPTY;self.bridge.refresh(force=True)
        self.assertEqual(len(self.state()['reservations']),1);self.assertEqual(self.bridge.review,1)
        calls=self.rows.calls;self.bridge.refresh(force=True);self.assertEqual(self.rows.calls,calls)
    def test_explicit_cancellation_releases_only_own_record(self):
        self.state();self.content[self.feeds[0]['url']]=ics(status='CANCELLED');self.bridge.refresh(force=True)
        self.assertEqual(self.state()['reservations'],[])
    def test_date_move_preserves_old_interval_without_repeated_writes(self):
        self.state();self.content[self.feeds[0]['url']]=ics(start='20270114',end='20270116');self.bridge.refresh(force=True)
        r=self.rows.rows[0]['fields'];self.assertEqual((r['CHECK-IN'],r['CHECK-OUT']),('2027-01-12','2027-01-16'))
        calls=self.rows.calls;self.bridge.refresh(force=True);self.assertEqual(self.rows.calls,calls)
    def test_one_invalid_feed_prevents_all_initial_imports(self):
        self.content[self.feeds[3]['url']]='broken'
        self.state();self.assertEqual(self.rows.calls,0);self.assertTrue(self.bridge.error)
        with self.assertRaises(ArchiveUnavailable):self.store.save_direct(self.payload)
    def test_uncertain_write_not_retried(self):
        self.rows.fail=True;self.state();self.assertTrue(self.store.uncertain)
        self.bridge.refresh(force=True);self.assertEqual(self.rows.calls,1)
    def test_conflict_checked_against_imported_blocks(self):
        with self.assertRaises(Conflict):self.store.save_direct(self.payload)
        self.assertEqual(self.rows.calls,1)
    def test_checkout_night_remains_available(self):
        self.state();self.store.save_direct({**self.payload,'check_in':'2027-01-15','check_out':'2027-01-16'})
        self.assertEqual(self.rows.calls,2)
    def test_export_contains_no_guest_financial_or_source_secrets(self):
        self.state();raw=calendar_bytes(self.store).decode()
        self.assertIn('DTEND;VALUE=DATE:20270115',raw)
        self.assertNotIn('Ospite',raw);self.assertNotIn('private-test',raw);self.assertNotIn('airbnb:ical',raw)
        self.assertIn('SUMMARY:balcone-1 - occupata',raw)
        self.assertEqual(len(parse_calendar(raw)),1)
    def test_failed_feed_does_not_export_empty_calendar(self):
        self.content[self.feeds[0]['url']]='broken'
        with self.assertRaises(ArchiveUnavailable):calendar_bytes(self.store)
    def test_non_airbnb_urls_and_incomplete_mapping_rejected(self):
        feeds=copy.deepcopy(self.feeds);feeds[0]['url']='https://localhost/calendar/ical/1.ics'
        with self.assertRaises(ValueError):CalendarBridge(self.store,feeds)
        with self.assertRaises(ValueError):CalendarBridge(self.store,self.feeds[:4])
    def test_malformed_dates_recurrences_and_duplicate_uid_rejected(self):
        for raw in [ics(end='20270112'),ics().replace('SUMMARY:Reserved','RRULE:FREQ=DAILY'),
                    ics().replace('DTSTART;VALUE=DATE','DTSTART'),ics().replace('END:VCALENDAR',ics().split('BEGIN:VEVENT')[1].replace('VERSION:2.0',''))]:
            with self.assertRaises((ValueError,KeyError)):parse_calendar(raw)

if __name__=='__main__':unittest.main()
