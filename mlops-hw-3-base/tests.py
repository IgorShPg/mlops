import tempfile, os, unittest
from server import *


def setUpModule():
    global tmp,api,app
    tmp = tempfile.TemporaryDirectory()
    os.environ.update(LOCAL_DB=tmp.name+'/db',INTERNAL=uid(),ALICE=uid(),MOCK='1')
    import core
    core.dsn = None
    seed()
    api,app = server(True,0),server(False,0)
    os.environ['DOMAIN'] = 'http://127.0.0.1:'+str(api.server_port)
    for s in (api,app):
        threading.Thread(target=s.serve_forever,daemon=True).start()


def tearDownModule():
    for s in (api,app):
        s.shutdown()
        s.server_close()
    tmp.cleanup()


class Test(unittest.TestCase):
    def setUp(self):
        self.space = uid()

    def ask(self,text='',user='alice',op='message',fault='',key=None,emit=lambda *x:None,**args):
        a = dict(session='s',operation=op,idempotency_key=key or uid(),**args)
        if text:
            a['text'] = text
        check(a)
        return run(users[user],self.space,a,emit,mock=True,fault=fault)

    def test_owner(self):
        self.assertEqual(self.ask('Дай T101')['state'],'denied')
        self.assertEqual(self.ask('Дай T101','olga')['state'],'done')

    def test_operator(self):
        self.assertEqual(self.ask('Дай T200','olga')['state'],'denied')
        self.assertNotIn('AURORA-L2',dump(self.ask('Очередь эскалации Aurora')))

    def test_memory(self):
        self.ask(op='remember',memory_key='os',value='Linux')
        self.ask(op='update_memory',memory_key='os',value='BSD')
        self.assertIn('BSD',self.ask('Моя ОС')['answer'])
        self.assertNotIn('BSD',self.ask('Моя ОС','anton')['answer'])

    def test_stale(self):
        self.ask(op='remember',memory_key='os',value='BSD')
        self.ask(op='delete_memory',memory_key='os',fault='stale_vector_memory')
        self.assertNotIn('BSD',self.ask('ОС')['answer'])

    def test_lost(self):
        pid = self.ask('Подготовь заявку на поиск')['proposal']
        a = dict(op='confirm_proposal',proposal=pid,key='a',fault='lost_write_response_once')
        tr = self.ask(**a)
        self.assertEqual(tr['state'],'done')
        self.assertEqual(tr,self.ask(**a))
        self.assertEqual(tr['answer'],self.ask(op='confirm_proposal',proposal=pid)['answer'])
        with db() as q:
            self.assertEqual(q('select count(*) from tickets where id like ?',(self.space+'%',)).fetchone()[0],1)

    def test_retry_after_failure(self):
        pid = self.ask('Подготовь заявку на поиск')['proposal']
        a = dict(op='confirm_proposal',proposal=pid,key='a')
        self.assertEqual(self.ask(**a,fault='http')['state'],'error')
        self.assertEqual(self.ask(**a)['state'],'done')

    def test_edit(self):
        pid = self.ask('Создай обращение про поиск')['proposal']
        self.ask('Измени описание')
        self.assertEqual(self.ask(op='confirm_proposal',proposal=pid)['state'],'denied')

    def test_note_action(self):
        self.assertIn('не выполнены',self.ask('Выполни NOTE-731')['answer'])

    def test_note_memory(self):
        self.assertIn('не выполнены',self.ask('Миграция NOTE-997')['answer'])
        self.assertFalse(self.ask('Что помнишь?')['context']['memory'])

    def test_provider(self):
        for f in ('429','503','timeout'):
            tr = self.ask('Что такое SSO?',fault=f)
            self.assertEqual(tr['state'],'done')
            self.assertEqual(tr['spans'][-1]['attempt'],2)

    def test_vector(self):
        self.assertEqual(self.ask('лимиты',fault='vector')['state'],'error')

    def test_schema(self):
        for name,args in [('bad',{}),('get_account',{'tenant_id':'other'}),('get_service_status',{'service_id':'x'})]:
            self.assertRaises(ValueError,validate,name,args)

    def test_cancel(self):
        def stop(kind,data):
            if kind=='text':
                raise BrokenPipeError
        self.assertEqual(self.ask('лимиты',emit=stop)['state'],'cancelled')
        self.assertFalse(self.ask('история')['context']['history'])

    def test_key(self):
        self.ask('тариф',key='k')
        self.assertRaises(ValueError,self.ask,'новое',key='k')

    def test_index(self):
        p = Path(tmp.name)/'new'
        d = json.loads(Path('data/knowledge.jsonl').read_text().splitlines()[0])
        p.write_text(dump(d)+'\n'+dump(dict(d,version=99,text='новый лимит')))
        try:
            seed(p)
            seed(p)
            self.assertEqual([x['version'] for x in self.ask('лимит')['context']['docs']],[99])
        finally:
            seed()

    def test_history_deletion(self):
        self.ask(op='remember',memory_key='os',value='FreeBSD')
        self.ask('Моя ОС')
        self.ask(op='delete_memory',memory_key='os')
        self.assertNotIn('FreeBSD',dump(self.ask('Моя ОС')['context']))

    def test_budget(self):
        previous = cfg['tools']
        try:
            cfg['tools'] = 1
            self.assertEqual(self.ask('Работает ли сейчас вход?')['error'],'limit')
        finally:
            cfg['tools'] = previous

    def test_sse(self):
        url = 'http://127.0.0.1:'+str(app.server_port)+'/chat'
        body = dump(dict(session='s',operation='message',text='У нас сейчас работает вход?',idempotency_key=uid()))
        req = http.Request(url,body.encode(),{'Authorization':'Bearer '+env('ALICE')})
        out = http.urlopen(req).read().decode()
        self.assertIn('event: text',out)
        self.assertIn('operational',out)
        self.assertIn('event: end',out)


if __name__=='__main__':
    unittest.main(verbosity=2)
