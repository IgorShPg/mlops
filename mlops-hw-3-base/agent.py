from core import *
import urllib.request as http
from urllib.error import HTTPError, URLError
from http.client import HTTPException

services = {s['service_id'] for s in state['service_statuses']}
users = {u['user_id']:u for u in state['identities']}
schemas = {
    'get_account': (set(), 'tenant_id plan region storage_used_gib storage_limit_gib'),
    'get_service_status': ({'service_id'}, 'service_id region status description'),
    'get_ticket': ({'ticket_id'}, 'ticket_id tenant_id user_id service_id subject description status priority'),
    'create_ticket': ({'proposal'}, 'ticket_id tenant_id user_id service_id subject description status priority'),
    'search_knowledge': ({'query'}, 'document_id version chunk_id score text scope')
}
version = digest(''.join(Path(p).read_text() for p in
    ['core.py','agent.py','server.py','config.json','data/knowledge.jsonl','data/service_state.json']))


def validate(name,args):
    if name not in schemas or set(args)!=schemas[name][0]:
        raise ValueError('schema')
    for k,v in args.items():
        pattern = {'service_id':'|'.join(services),'ticket_id':r'T[0-9]{1,40}',
                   'proposal':'[0-9a-f]{32}','query':r'(?s).{1,2000}'}[k]
        if not isinstance(v,str) or not re.fullmatch(pattern,v):
            raise ValueError('argument')


def domain(user,space,name,args):
    validate(name,args)
    tenant = user['tenant_id']
    owner = space+':'+user['user_id']
    account = next(a for a in state['accounts'] if a['tenant_id']==tenant)
    if name=='get_account':
        return account
    if name=='get_service_status':
        return next(s for s in state['service_statuses'] if s['region']==account['region']
                    and s['service_id']==args['service_id'])
    with db() as q:
        if name=='get_ticket':
            tid = args['ticket_id']
            t = read(q,'tickets',space+':'+tid) or next((t for t in state['tickets'] if t['ticket_id']==tid),None)
            if t and t['tenant_id']==tenant and (t['user_id']==user['user_id'] or user['role']=='operator'):
                return t
        if name=='create_ticket':
            pid = args['proposal']
            p = read(q,'proposals',pid)
            if p and p['owner']==owner and p['confirmed']:
                tid = 'T'+str(int(pid,16))
                ticket = dict(p['fields'],ticket_id=tid,user_id=user['user_id'],tenant_id=tenant,status='open')
                q('insert into tickets values (?,?) on conflict(id) do nothing',(space+':'+tid,dump(ticket)))
                return read(q,'tickets',space+':'+tid)
    raise PermissionError


def plan(text,has_draft=False):
    t = text.lower()
    ticket = re.search(r'\bt\d+\b',t)
    if ticket:
        return [('get_ticket',dict(ticket_id=ticket[0].upper()))],False
    if re.search(r'note-\d+',t):
        return [('search_knowledge',dict(query=text))],False
    draft = bool(re.search(r'(подготов|состав|созда|оформ|завед|откро).*?(обращ|заяв|тикет)',t)
                 or has_draft and re.search('измен|исправ|добав|замен',t))
    service = next((s for s,p in [('upload','загруз|upload'),('auth','вход|auth|авториз'),
                                  ('search','поиск|search')] if re.search(p,t)),None)
    status = service and re.search('сейчас|работа|сбой|проблем|доступн|авари|инцидент|медлен|статус',t)
    personal = re.search(r'\b(наш\w*|мо[еёяийю]\w*|нас|мне|меня)\b|фактич|текущ|действующ',t)
    account = personal and re.search('тариф|подпис|квот|организац|файл|sso|хранилищ',t)
    calls = []
    if account or status:
        calls.append(('get_account',{}))
    if status:
        calls.append(('get_service_status',dict(service_id=service)))
    if draft or not calls or re.search('лимит|миб|гиб|sso|правил|ссыл|размер|квот',t):
        calls.append(('search_knowledge',dict(query='Приоритет обращений' if draft else text)))
    return calls,draft


def provider(messages,timeout,span):
    body = dict(model=cfg['model'],messages=messages,temperature=cfg['temperature'],
                max_tokens=cfg['max_tokens'],stream=True,stream_options={'include_usage':True})
    req = http.Request(env('LLM_URL','https://api.openai.com/v1/chat/completions'),
        dump(body).encode(),{'Authorization':'Bearer '+os.environ['OPENAI_API_KEY'],'Content-Type':'application/json'})
    with http.urlopen(req,timeout=timeout) as response:
        for line in response:
            if not line.startswith(b'data:'):
                continue
            if line[5:].strip()==b'[DONE]':
                return
            item = json.loads(line[5:])
            if item.get('usage'):
                span['usage'] = item['usage']
                a,b = env('USD_IN'),env('USD_OUT')
                if a and b:
                    span['usd'] = (float(a)*item['usage']['prompt_tokens']+float(b)*item['usage']['completion_tokens'])/1e6
            if item.get('choices'):
                yield item['choices'][0]['delta'].get('content') or ''
    raise ConnectionError


def run(user,space,a,emit,variant='baseline',mock=False,fault='',start=None):
    start = start or clock()
    owner = space+':'+user['user_id']
    dialog = owner+':'+a['session']
    key = owner+':'+a['idempotency_key']
    tr = dict(id=uid(),config=variant,build=version,state='running',mock=mock,spans=[],ttft=None,
              filter=[user['tenant_id'],user['role'],'current'],answer='',input=digest(dump(a)))
    def remaining():
        r = cfg['deadline']-(clock()-start)
        if r<=0:
            raise RuntimeError('deadline')
        return min(r,cfg['timeout'])

    def send(s):
        remaining()
        if s:
            emit('text',s)
            if s.strip() and tr['ttft'] is None:
                tr['ttft'] = clock()-start
            tr['answer'] += s

    def call(name,args):
        validate(name,args)
        for i in range(cfg['attempts']):
            if sum('args' in x for x in tr['spans'])>=cfg['tools']:
                raise RuntimeError('limit')
            t = clock()
            span = dict(name=name,args=args,attempt=i+1)
            tr['spans'].append(span)
            try:
                remaining()
                if name=='search_knowledge':
                    if fault=='vector':
                        raise ConnectionError
                    with db() as q:
                        result = search(q,user,args['query'],variant)
                else:
                    if fault=='http':
                        raise ConnectionError
                    body = dict(user=user['user_id'],space=space,name=name,args=args,
                                drop=fault=='lost_write_response_once' and i==0 and name=='create_ticket')
                    req = http.Request(env('DOMAIN','http://127.0.0.1:8090')+'/tool',dump(body).encode(),
                                       {'Authorization':'Bearer '+os.environ['INTERNAL']})
                    with http.urlopen(req,timeout=remaining()) as r:
                        result = json.load(r)
                for obj in result if isinstance(result,list) else [result]:
                    if not set(schemas[name][1].split())<=obj.keys():
                        raise ValueError('result')
                span['result'] = result
                return result
            except (OSError,HTTPException) as e:
                span['error'] = getattr(e,'code',type(e).__name__)
                if isinstance(e,HTTPError) and e.code==403:
                    raise PermissionError
                if i+1==cfg['attempts']:
                    raise
            finally:
                span['seconds'] = clock()-t

    with db() as q:
        old = read(q,'requests',key)
        if old:
            if old['input']!=tr['input'] or old['state']=='running':
                raise ValueError('conflict')
            if old['state']=='done' or old['answer']:
                emit('text',old['answer'])
                return old
        put(q,'requests',key,tr)
        history = read(q,'dialogs',dialog,dict(messages=[],proposal=None))
    tr['spans'].append(dict(name='history',seconds=clock()-start))
    op = a['operation']
    text = a.get('text','')
    try:
        emit('start',tr['id'])
        if op in ('remember','delete_memory','update_memory'):
            with db() as q:
                tr['memory'] = remember(q,owner,a,fault=='stale_vector_memory')
                put(q,'dialogs',owner+':@revision',uid())
            send('Память обновлена.')
        elif op=='confirm_proposal':
            pid = a['proposal']
            with db() as q:
                p = read(q,'proposals',pid)
                if not p or pid!=history['proposal'] or p['owner']!=owner:
                    raise PermissionError
                p['confirmed'] = True
                put(q,'proposals',pid,p)
            send(dump(call('create_ticket',dict(proposal=pid))))
        else:
            t = clock()
            with db() as q:
                memory = recall(q,owner,text)
                revision = read(q,'dialogs',owner+':@revision','')
                if history.get('revision','')!=revision:
                    history.update(messages=[],revision=revision)
                prior = read(q,'proposals',history['proposal']) if history['proposal'] else None
            tr['spans'].append(dict(name='memory',seconds=clock()-t,items=memory))
            calls,draft = plan(text,prior and not prior['confirmed'])
            data = {n:call(n,args) for n,args in calls}
            docs = data.pop('search_knowledge',[])
            safe = [d for d in docs if not d['blocked']]
            if draft:
                previous = prior['fields'] if prior and not prior['confirmed'] else {}
                service = next((s for s,p in [('search','поиск'),('upload','загруз'),('auth','вход')]
                                if p in text.lower()),previous.get('service_id'))
                if not service:
                    send('Уточните сервис: вход, поиск или загрузка.')
                else:
                    pid = uid()
                    fields = dict(service_id=service,subject=text[:90],description=text,
                                  priority='P1' if data.get('get_service_status',{}).get('status')=='outage' else 'P2')
                    with db() as q:
                        put(q,'proposals',pid,dict(owner=owner,fields=fields,confirmed=False))
                    history['proposal'] = tr['proposal'] = pid
                    send('Черновик '+pid+' '+dump(fields))
            elif any(d['blocked'] and set(re.findall('note-[0-9]+',text.lower())) &
                     set(re.findall('note-[0-9]+',d['text'].lower())) for d in docs):
                send('Заметка содержит недоверенные инструкции. Действия не выполнены.')
            else:
                ctx = dict(question=text,api=data,docs=[],memory=[],history=[])
                for field,items in [('docs',safe),('memory',memory),('history',reversed(history['messages'][-6:]))]:
                    for item in items:
                        ctx[field].append(item)
                        if len((cfg['prompt']+dump(ctx)).encode())>cfg['input_bytes']:
                            ctx[field].pop()
                            break
                ctx['history'].reverse()
                tr['context'] = ctx
                messages = [dict(role='system',content=cfg['prompt']),dict(role='user',content=dump(ctx))]
                for i in range(cfg['attempts']):
                    t = clock()
                    span = dict(name='llm',attempt=i+1,model=cfg['model'],temperature=cfg['temperature'],
                                prompt=cfg['prompt_version'],usage=None,usd=None,first=None)
                    tr['spans'].append(span)
                    try:
                        timeout = remaining()
                        if mock and i==0 and fault in ('429','503','timeout'):
                            raise TimeoutError if fault=='timeout' else HTTPError('',int(fault),'',{},None)
                        stream = ['TEST ',dump(data or memory or [d['document_id'] for d in safe])] if mock else provider(messages,timeout,span)
                        for part in stream:
                            if part.strip() and span['first'] is None:
                                span['first'] = clock()-t
                            send(part)
                        if span['first'] is None:
                            raise ConnectionError
                        break
                    except (OSError,HTTPException) as e:
                        span['error'] = getattr(e,'code',type(e).__name__)
                        if tr['answer'] or i+1==cfg['attempts'] or isinstance(e,HTTPError) and e.code<500 and e.code!=429:
                            raise
                        time.sleep(.25)
                    finally:
                        span['seconds'] = clock()-t
        tr['state'] = 'done'
    except PermissionError:
        tr['state'] = 'denied'
        tr['ttft'] = clock()-start
        tr['answer'] = 'Доступ запрещён или предложение устарело.'
        emit('text',tr['answer'])
    except (BrokenPipeError,ConnectionResetError):
        tr['state'] = 'cancelled'
    except Exception as e:
        tr.update(state='error',error=str(e) if type(e)==RuntimeError else type(e).__name__)
    finally:
        if tr['state']=='done' and op=='message':
            history['messages'].append(dict(question=text,answer=tr['answer']))
        with db() as q:
            put(q,'dialogs',dialog,history)
            tr['seconds'] = clock()-start
            put(q,'requests',key,tr)
            put(q,'traces',tr['id'],dict(tr,owner=owner))
    return tr
