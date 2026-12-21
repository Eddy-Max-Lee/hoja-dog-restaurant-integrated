import asyncio
import os
import tempfile
import unittest
from datetime import datetime,timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

os.environ['PROVIDER']='mock'
os.environ['MCP_TOKEN']='test-only-secret-'+'a'*40
import foodcall as f

class FoodCallTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.old=f.DB;f.DB=self.tmp.name+'/db.sqlite'
    def tearDown(self):f.DB=self.old;self.tmp.cleanup()
    def prep(self,mode='test',budget=100):
        return f.prepare(mode,'0912345678','測試店','測試飲料',1,'無糖','少冰',True,(datetime.now(ZoneInfo('Asia/Taipei'))+timedelta(hours=1)).isoformat(),budget,99,'')
    def test_normalization(self):
        self.assertEqual(f.normalize('0912-345-678'),'+886912345678');self.assertEqual(f.normalize('02-2799-6069'),'+886227996069')
        for n in ['119','+12025550101','0800123456','090123','+8860227996069']:
            with self.assertRaises(ValueError):f.normalize(n)
    def test_budget(self):
        with self.assertRaises(ValueError):self.prep(budget=98)
    def test_no_implicit_confirmation(self):
        p=self.prep()
        with self.assertRaises(ValueError):asyncio.run(f.dispatch(p['plan_id'],False))
        self.assertEqual(f.get_call(p['plan_id'])['status'],'prepared')
    def test_mock_idempotent(self):
        p=self.prep();r=asyncio.run(f.dispatch(p['plan_id'],True));again=asyncio.run(f.dispatch(p['plan_id'],True))
        self.assertEqual(r,again);self.assertEqual(r['status'],'mock_completed');self.assertFalse(r['real_call_attempted']);self.assertEqual(r['result'],'simulated_only')
    def test_mock_cannot_be_upgraded(self):
        p=self.prep()
        with patch.object(f,'PROVIDER','twilio'):
            with self.assertRaises(ValueError):asyncio.run(f.dispatch(p['plan_id'],True))
    def test_live_disabled(self):
        with patch.object(f,'PROVIDER','twilio'):
            p=self.prep('order')
            with self.assertRaises(ValueError):asyncio.run(f.dispatch(p['plan_id'],True))
    def test_allowlist(self):
        with patch.object(f,'PROVIDER','twilio'),patch.object(f,'SID','AC'+'1'*32),patch.object(f,'AUTH','fake'),patch.object(f,'FROM','+12025550101'),patch.object(f,'BASE','https://example.test'),patch.dict(os.environ,{'TEST_ALLOWLIST':''}):
            p=self.prep();
            with self.assertRaisesRegex(ValueError,'ALLOWLIST'):asyncio.run(f.dispatch(p['plan_id'],True))
    def test_live_test_requires_one_time_operator_approval(self):
        with patch.object(f, 'PROVIDER', 'twilio'), patch.object(f, 'SID', 'AC' + '1' * 32), patch.object(f, 'AUTH', 'fake'), patch.object(f, 'FROM', '+12025550101'), patch.object(f, 'BASE', 'https://example.test'), patch.dict(os.environ, {'TEST_ALLOWLIST': '+886912345678', 'ENABLE_REAL_ORDERS': 'false'}), patch.object(f.httpx, 'AsyncClient') as carrier:
            plan_id = self.prep()['plan_id']
            with self.assertRaisesRegex(ValueError, '核准碼'):
                asyncio.run(f.dispatch(plan_id, True))
            carrier.assert_not_called()
            approval = f.arm(plan_id)
            with self.assertRaisesRegex(ValueError, '核准碼'):
                asyncio.run(f.dispatch(plan_id, True, 'wrong'))
            carrier.assert_not_called()
            carrier.return_value.__aenter__.return_value.post.return_value = f.httpx.Response(
                201, json={'sid': 'CA' + '1' * 32}
            )
            sent = asyncio.run(f.dispatch(plan_id, True, approval))
            carrier.assert_called_once()
            self.assertEqual(sent['status'], 'queued')
            self.assertEqual(asyncio.run(f.dispatch(plan_id, True, approval)), sent)
            carrier.assert_called_once()
            with f.db() as connection:
                self.assertIsNone(f.get(connection, plan_id)['approved_hash'])

    def test_fallback_and_budget(self):
        s=self.prep('order')['order']
        stage,res,effective,q,_=f.transition('custom','不可以',s,None,None);self.assertEqual(stage,'fixed')
        stage,res,effective,q,_=f.transition(stage,'可以',s,effective,q);self.assertEqual(effective,'店家固定比例')
        self.assertEqual(f.transition('price','一百零五元',s,effective,q)[0],'end')
        stage,res,effective,q,_=f.transition(stage,'九十九元',s,effective,q);self.assertEqual((stage,q),('pickup',99))
        stage,res,effective,q,_=f.transition(stage,'可以',s,effective,q);self.assertEqual((stage,res),('commit','commit_sent'))
        self.assertEqual(f.transition(stage,'已接單',s,effective,q)[1],'store_reported_accepted')
    def test_unknown_does_not_commit(self):
        s=self.prep('order')['order'];self.assertEqual(f.transition('pickup','可能吧',s,'固定',99)[0],'end');self.assertEqual(f.transition('commit','',s,'固定',99)[1],'commit_outcome_uncertain')
    def test_test_never_order(self):
        s=self.prep()['order'];self.assertIn('不是正式訂單',f.utterance('test',s));self.assertEqual(f.transition('test','聽得清楚',s,None,None)[1],'test_heard')
    def test_xml_escaping(self):
        self.assertIn(b'&amp;',f.twiml('a&b','https://example.test/a?x=1&y=2').body)
    def test_live_requires_operator_code(self):
        with patch.object(f,'PROVIDER','twilio'),patch.object(f,'SID','AC'+'1'*32),patch.object(f,'AUTH','fake'),patch.object(f,'FROM','+12025550101'),patch.object(f,'BASE','https://example.test'),patch.dict(os.environ,{'ENABLE_REAL_ORDERS':'true','ORDER_ALLOWLIST':'+886912345678'}):
            p=self.prep('order')
            with self.assertRaisesRegex(ValueError,'核准碼'):asyncio.run(f.dispatch(p['plan_id'],True))
            f.arm(p['plan_id'])
            with self.assertRaisesRegex(ValueError,'核准碼'):asyncio.run(f.dispatch(p['plan_id'],True,'wrong'))

if __name__=='__main__':unittest.main()
