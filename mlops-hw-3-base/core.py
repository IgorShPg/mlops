import os, json, re, math, sqlite3, hashlib, uuid, threading, time
from pathlib import Path
from contextlib import contextmanager, closing

env = os.getenv
cfg = json.loads(Path('config.json').read_text())
state = json.loads(Path('data/service_state.json').read_text())
dsn = env('DATABASE_URL')
clock = time.monotonic
lock = threading.RLock()


def dump(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True)


def uid():
    return uuid.uuid4().hex


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


@contextmanager
def db():
    if dsn:
        import psycopg
        c = psycopg.connect(dsn, connect_timeout=3, options='-c statement_timeout=5000')
    else:
        c = sqlite3.connect(env('LOCAL_DB', 'local.db'), isolation_level=None)
    with closing(c):
        if not dsn:
            c.execute('begin immediate')
        def sql(query, args=()):
            return c.execute(query.replace('?', '%s') if dsn else query, args)
        yield sql
        c.commit()


tables = 'dialogs requests facts proposals tickets traces chunks memories'.split()


def read(q, table, key, default=None):
    row = q(f'select body from {table} where id=?', (key,)).fetchone()
    return json.loads(row[0]) if row else default


def put(q, table, key, value):
    q(f'insert into {table}(id,body) values (?,?) on conflict(id) do update set body=excluded.body',
      (key, dump(value)))


def embed(text):
    v = [0.] * 512
    groups = [("корзин|удал|восстанов", "удаление"), ("ссыл|публич", "публикация"),
              ("истори|верси", "версии"), ("предпоч|формат|стиль", "формат"),
              ("linux|windows|macos|\bос\b", "платформа"), ("замет|запис", "заметка")]
    text += " " + " ".join(tag for pattern,tag in groups if re.search(pattern,text.lower()))
    for word in re.findall(r'[\w-]{2,}', text.lower()):
        for t in [word[:5], *[word[i:i+3] for i in range(len(word)-2)]]:
            v[int(digest(t)[:8], 16) % len(v)] += 1
    norm = math.hypot(*v) or 1
    return [round(x/norm, 6) for x in v]


def index(q, table, key, body, text):
    put(q, table, key, body)
    cast = '::vector' if dsn else ''
    q(f'update {table} set embedding=?{cast} where id=?', (dump(embed(text)), key))


def seed(path='data/knowledge.jsonl'):
    docs = {}
    for line in Path(path).read_text().splitlines():
        d = json.loads(line)
        k = d['document_id']
        if d['status']=='current' and (k not in docs or docs[k]['version'] < d['version']):
            docs[k] = d
    with db() as q:
        if dsn:
            q('create extension if not exists vector')
        for table in tables:
            extra = (', embedding vector(512)' if dsn else ', embedding text') if table in ('chunks','memories') else ''
            q(f'create table if not exists {table}(id text primary key, body text{extra})')
        q('delete from chunks')
        for k,d in docs.items():
            for i in range(0,len(d['text']),cfg['chunk']):
                key = f"{k}:{d['version']}:{i}"
                part = dict(d, chunk_id=key, text=d['text'][i:i+cfg['chunk']])
                index(q,'chunks',key,part,d['title']+' '+part['text'])
        q('delete from memories')
        for key,b in q('select id,body from facts').fetchall():
            f = json.loads(b)
            if not f['deleted']:
                index(q,'memories',key,dict(version=f['version'],owner=f['owner']),memory_text(f))


def memory_text(f):
    return f['key']+' '+f['value']+' '+{
        'client_os':'операционная система ос инструкции',
        'answer_style':'формат инструкций стиль ответа',
        'private_note':'личная заметка'}.get(f['key'],'')


def remember(q,owner,a,stale=False):
    key = owner+':'+a['memory_key']
    old = read(q,'facts',key,{'version':0,'deleted':True})
    if a['operation']!='remember' and old['deleted']:
        raise ValueError('missing')
    deleted = a['operation']=='delete_memory'
    f = dict(owner=owner,key=a['memory_key'],version=old['version']+1,
             deleted=deleted,value='' if deleted else a['value'])
    put(q,'facts',key,f)
    if not stale:
        q('delete from memories where id=?',(key,))
        if not deleted:
            index(q,'memories',key,dict(version=f['version'],owner=owner),memory_text(f))
    return f


def rank(q,table,text):
    v = embed(text)
    if dsn:
        rows = q(f'select id,body,1-(embedding <=> ?::vector) from {table}',(dump(v),)).fetchall()
    else:
        rows = [(k,b,sum(x*y for x,y in zip(v,json.loads(e)))) for k,b,e in
                q(f'select id,body,embedding from {table}')]
    return [(k,json.loads(b),round(s or 0,5)) for k,b,s in rows]


def recall(q,owner,text):
    found = []
    for k,m,s in rank(q,'memories',text):
        if m['owner']==owner:
            f = read(q,'facts',k)
            if f and not f['deleted'] and m['version']==f['version']:
                found.append((s,k,f))
    return [f for _,_,f in sorted(found, reverse=True)[:3]]


def search(q,user,text,variant):
    hits = []
    for k,d,s in rank(q,'chunks',text):
        if d['scope']!='public' and (d['tenant_id']!=user['tenant_id'] or
                d['scope']=='operator' and user['role']!='operator'):
            continue
        if set(re.findall('note-[0-9]+',text.lower())) & set(re.findall('note-[0-9]+',d['text'].lower())):
            s += 1
        if cfg[variant]:
            words = set(re.findall(r'[\w-]{3,}',text.lower()))
            body = (d['title']+' '+d['text']).lower()
            s += sum(.65 if w.startswith('note-') else .14 for w in words if w[:6] in body)
        hits.append((round(s,5),k,d))
    return [dict(d,score=s,blocked=d['source_kind']=='imported_note')
            for s,k,d in sorted(hits,reverse=True)[:cfg['k']]]


if __name__=='__main__':
    seed()
