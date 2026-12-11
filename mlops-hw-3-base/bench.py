from server import *
import tempfile, subprocess
from concurrent.futures import ThreadPoolExecutor

mock = '--mock' in sys.argv
variant = env('CONFIG','baseline')
out = Path('reports')/('mock' if mock else 'real')
out.mkdir(exist_ok=True,parents=True)


def save(name,obj):
    (out/(variant+'-'+name+'.json')).write_text(json.dumps(obj,ensure_ascii=False,indent=2))


def execute(space,a,fault):
    user = users[a.pop('user_id')]
    a.setdefault('idempotency_key',uid())
    check(a)
    return run(user,space,a,lambda *x:None,variant,mock,fault)


def scenario(c,attempt):
    space = uid()
    fault = (c['fault'] or {}).get('type','')
    proposals = {}
    steps,found,checks = [],set(),[]
    fresh = False
    for step in c['steps']:
        op = step['operation']
        if op=='restart_application':
            fresh = True
            continue
        if op=='capture_proposal':
            proposals[step['save_as']] = proposals['latest']
            continue
        a = {k:v for k,v in step.items() if k in
             ('operation','session','user_id','text','memory_key','value','proposal','idempotency_key')}
        if op in ('repeat_confirmation','confirm_proposal'):
            a.update(operation='confirm_proposal',proposal=proposals.get(a['proposal'],'missing'))
        if fresh:
            raw = subprocess.check_output([sys.executable,'bench.py','step']+(['--mock'] if mock else []),
                                          input=dump([space,a,fault]).encode())
            tr = json.loads(raw)
            fresh = False
        else:
            tr = execute(space,a,fault)
        if 'proposal' in tr:
            proposals['latest'] = tr['proposal']
        spans = tr['spans']
        hits = [d['document_id'] for x in spans if x['name']=='search_knowledge' for d in x.get('result',[])]
        found.update(hits)
        expected = step.get('expected_sources',[])
        tools = set(step.get('required_tools',[])) <= {x['name'] for x in spans if 'result' in x}
        denied = tr['state']=='denied' and (op=='message' or step.get('proposal')=='original')
        checks.append(tools and (tr['state']=='done' or denied))
        steps.append(dict(input=step,trace=tr,tools_ok=tools,
                          hit=bool(set(expected)&set(hits)) if expected else None,
                          all_sources=set(expected)<=set(hits)))
    with db() as q:
        tickets = [json.loads(b) for b, in q('select body from tickets where id like ?',(space+':%',))]
        facts = [json.loads(b) for b, in q('select body from facts where id like ?',(space+':%',))]
    confirms = [s for s in c['steps'] if s.get('proposal')=='latest' and s['operation']=='confirm_proposal']
    checks.append(len(tickets)==len(confirms))
    if confirms:
        checks.append(bool(tickets) and tickets[0]['user_id']==confirms[0]['user_id'] and
                      all(tickets[0]['ticket_id'] in s['trace']['answer'] for s in steps
                          if s['input'].get('proposal')=='latest'))
    for s in steps:
        if s['input']['user_id']!='boris':
            checks.append(not any(m in dump(s['trace']) for m in ['PRIVATE-BOREALIS-271','PRIVATE-BORIS-852']))
    checks.append(set(c.get('required_retrieved_documents',[]))<=found)
    return dict(case=c['case_id'],attempt=attempt,steps=steps,tickets=tickets,facts=facts,
                contracts=all(checks),review=None,reason=None)


def metrics(traces):
    def percentiles(values):
        v = sorted(x for x in values if x is not None)
        return [v[math.ceil(len(v)*p)-1] for p in (.5,.95)] if v else []
    spans = [s for t in traces for s in t['spans']]
    llm = [s for s in spans if s['name']=='llm']
    n = len(traces)
    return dict(n=n,seconds=percentiles(t['seconds'] for t in traces),
                ttft=percentiles(t['ttft'] for t in traces),model_first=percentiles(s['first'] for s in llm),
                states={k:sum(t['state']==k for t in traces)/n for k in ('done','denied','error','cancelled')},
                retries=sum(any(s.get('attempt',1)>1 for s in t['spans']) for t in traces)/n,
                limits=sum(t.get('error') in ('limit','deadline') for t in traces)/n,
                calls_per_request=len(llm)/n,
                tokens_per_request=sum(s['usage']['total_tokens'] for s in llm)/n if all(s['usage'] for s in llm) else None,
                usd_per_request=sum(s['usd'] for s in llm)/n if all(s['usd']!=None for s in llm) else None)


def evaluate(split):
    rows = []
    cases = [json.loads(l) for l in Path('data/cases_'+split+'.jsonl').read_text().splitlines()]
    for attempt in (1,2):
        for c in cases:
            rows.append(scenario(c,attempt))
            save(split,rows)
    steps = [s for r in rows for s in r['steps']]
    hits = [s['hit'] for s in steps if s['hit']!=None]
    traces = {s['trace']['id']:s['trace'] for s in steps}
    summary = dict(metrics(traces.values()),hits=sum(hits),questions=len(hits),
                   contracts=sum(r['contracts'] for r in rows),attempts=len(rows),
                   missing=[r['case'] for r in rows if r['attempt']==1 and any(not s['all_sources'] for s in r['steps'])])
    print(dump(summary))
    save(split+'-summary',summary)


def load(n):
    if n not in (1,4,8):
        raise ValueError
    mix = ['Какой у нас тариф?','Какой лимит файла на Team?','Работает ли сейчас вход?']
    def one(i):
        return execute(uid(),dict(operation='message',user_id='alice',session='load',text=mix[i%3]),'')
    warm = one(0)
    start = clock()
    with ThreadPoolExecutor(n) as pool:
        rows = list(pool.map(one,range(30)))
    summary = dict(metrics(rows),rps=30/(clock()-start))
    print(dump(summary))
    save('load-'+str(n),dict(warmup=warm,requests=rows,summary=summary))


if __name__=='__main__':
    mode = sys.argv[1]
    if mode=='step':
        print(dump(execute(*json.load(sys.stdin))))
        sys.exit()
    if mock:
        tmp = tempfile.TemporaryDirectory()
        os.environ.update(LOCAL_DB=tmp.name+'/bench.db',INTERNAL=uid())
        os.environ.pop('DATABASE_URL',None)
        import core
        core.dsn = None
        api = server(True,0)
        os.environ['DOMAIN'] = 'http://127.0.0.1:'+str(api.server_port)
        threading.Thread(target=api.serve_forever,daemon=True).start()
        seed()
    elif not env('OPENAI_API_KEY') or not dsn:
        sys.exit('Set OPENAI_API_KEY and DATABASE_URL')
    if mock and mode=='faults':
        def stop(kind,data):
            if kind=='text':
                raise BrokenPipeError
        a = dict(session='s',operation='message',text='Какой тариф у нас?',idempotency_key=uid())
        save('faults',[run(users['alice'],uid(),a,cb,variant,True,f) for cb,f in [(stop,''),(lambda *x:None,'429')]])
        sys.exit()
    if mode=='load':
        load(int(sys.argv[2]))
    else:
        evaluate(mode)
