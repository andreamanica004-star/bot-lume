import json
from types import SimpleNamespace
import time
import unittest
from unittest.mock import AsyncMock
from bot_lume import build_application, extract
from test_booking_core import Table
from booking_core import BookingService, BookingError

class Models:
    def __init__(self): self.calls=0
    def generate_content(self,**kwargs):
        self.calls+=1
        return SimpleNamespace(text=json.dumps({'action':'booking','stanza':'Stanza 1','check_in':'2027-01-12','check_out':'2027-01-15','nome_ospite':'Ospite test'}))

class Flow(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.rooms=Table([{'id':'rec'+str(i),'fields':{'NOME STANZA':'Stanza '+str(i)}} for i in range(1,6)])
        self.bookings=Table()
        self.service=BookingService(self.rooms,self.bookings)
        self.client=SimpleNamespace(models=Models())
        self.cfg={'TELEGRAM_TOKEN':'1:offline-test','owners':{123},'model':'offline-model','writes':False}
        self.app=build_application(self.cfg,self.service,self.client)
        self.ctx=SimpleNamespace(user_data={})
    def update(self,uid=123,chat_type='private',chat_id=None):
        return SimpleNamespace(effective_user=SimpleNamespace(id=uid),
            effective_chat=SimpleNamespace(id=uid if chat_id is None else chat_id,type=chat_type),
            effective_message=SimpleNamespace(text='richiesta simulata',reply_text=AsyncMock()), update_id=456)
    def handler(self,name):
        for h in self.app.handlers[0]:
            if name in getattr(h,'commands',()): return h.callback
        raise AssertionError(name)
    def message(self): return self.app.handlers[0][-1].callback
    async def test_unrecognized_user_cannot_use_ai_or_database(self):
        u=self.update(uid=999)
        await self.message()(u,self.ctx)
        self.assertEqual(self.client.models.calls,0)
        self.assertEqual(self.bookings.calls,0)
        u.effective_message.reply_text.assert_not_awaited()
    async def test_group_rejected_even_for_owner(self):
        u=self.update(chat_type='group',chat_id=-1)
        await self.message()(u,self.ctx)
        self.assertEqual(self.client.models.calls,0)
    async def test_ai_only_prepares_no_remote_write(self):
        u=self.update()
        await self.message()(u,self.ctx)
        self.assertIn('draft',self.ctx.user_data)
        self.assertEqual(self.bookings.calls,0)
        self.assertIn('NON SALVATA',u.effective_message.reply_text.await_args.args[0])
    async def test_disabled_writes_stay_disabled(self):
        u=self.update()
        await self.message()(u,self.ctx)
        await self.handler('conferma_portali')(u,self.ctx)
        self.assertEqual(self.bookings.calls,0)
    async def test_confirmation_saves_once(self):
        self.cfg['writes']=True
        u=self.update()
        await self.message()(u,self.ctx)
        await self.handler('conferma_portali')(u,self.ctx)
        await self.handler('conferma_portali')(u,self.ctx)
        self.assertEqual(self.bookings.calls,1)
    async def test_expired_draft_not_saved(self):
        self.cfg['writes']=True
        u=self.update()
        await self.message()(u,self.ctx)
        self.ctx.user_data['draft']['expires']=time.monotonic()-1
        await self.handler('conferma_portali')(u,self.ctx)
        self.assertEqual(self.bookings.calls,0)
    async def test_cancel_does_not_delete_record(self):
        u=self.update()
        await self.message()(u,self.ctx)
        await self.handler('annulla')(u,self.ctx)
        self.assertNotIn('draft',self.ctx.user_data)
        self.assertEqual(self.bookings.calls,0)
    async def test_second_instruction_invalidates_old_draft(self):
        u=self.update()
        await self.message()(u,self.ctx)
        u.effective_message.text='x'*4001
        await self.message()(u,self.ctx)
        self.assertNotIn('draft',self.ctx.user_data)

class Extract(unittest.TestCase):
    def test_unknown_action_has_no_execution_path(self):
        client=SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kw:SimpleNamespace(text='{"action":"execute_code"}')))
        with self.assertRaises(BookingError): extract(client,'offline','test')

if __name__=='__main__': unittest.main()
