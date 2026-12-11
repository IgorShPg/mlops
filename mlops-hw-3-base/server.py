from agent import *
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import sys, secrets, html

active = set()
slots = threading.BoundedSemaphore(cfg['parallel'])


def check(a):
    op = a['operation']
    fields = {'message':['text'],'remember':['memory_key','value'],'update_memory':['memory_key','value'],
              'delete_memory':['memory_key'],'confirm_proposal':['proposal']}[op]
    if set(a)!=set(fields+['operation','session','idempotency_key']):
        raise ValueError
    for k,v in a.items():
        if not isinstance(v,str) or not v.strip() or len(v)>2000:
            raise ValueError
        if k not in ('text','value') and not re.fullmatch('[a-zA-Z0-9_-]{1,100}',v):
            raise ValueError


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def reply(self,obj,status=200,mime='application/json'):
        self.send_response(status)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.end_headers()
        self.wfile.write((obj if isinstance(obj,str) else dump(obj)).encode())

    def identity(self):
        token = self.headers.get('Authorization','')
        return next((u for k,u in users.items() if env(k.upper()) and
                     secrets.compare_digest(token,'Bearer '+env(k.upper()))),None)

    def do_GET(self):
        if self.path=='/health':
            with db() as q:
                n = q('select count(*) from chunks').fetchone()[0]
            if self.server.internal:
                return self.reply(dict(chunks=n))
            with http.urlopen(env('DOMAIN','http://127.0.0.1:8090')+'/health',timeout=4) as r:
                return self.reply(dict(domain=json.load(r),chunks=n,config=env('CONFIG','baseline')))
        user = self.identity()
        if not user:
            return self.reply({},401)
        if self.path.startswith('/trace/'):
            with db() as q:
                tr = read(q,'traces',self.path.split('/')[-1])
            if tr and tr['owner']=='live:'+user['user_id']:
                return self.reply('<meta charset=utf-8><pre>'+html.escape(json.dumps(tr,ensure_ascii=False,indent=2))+'</pre>',200,'text/html')
        self.reply({},404)

    def do_POST(self):
        start = clock()
        streaming = False
        try:
            n = int(self.headers.get('Content-Length',0))
            if not 0<n<=20000:
                raise ValueError
            a = json.loads(self.rfile.read(n))
            if self.server.internal:
                if self.path!='/tool' or self.headers.get('Authorization')!='Bearer '+os.environ['INTERNAL']:
                    raise PermissionError
                result = domain(users[a['user']],a['space'],a['name'],a['args'])
                if a['drop']:
                    self.close_connection = True
                    return
                return self.reply(result)
            user = self.identity()
            if not user or self.path!='/chat':
                raise PermissionError
            check(a)
            key = (user['user_id'],a['session'])
            request = (user['user_id'],'key',a['idempotency_key'])
            with lock:
                if key in active or request in active or not slots.acquire(False):
                    return self.reply({'error':'busy'},409)
                active.update([key,request])
            def emit(kind,data):
                nonlocal streaming
                if not streaming:
                    self.send_response(200)
                    self.send_header('Content-Type','text/event-stream; charset=utf-8')
                    self.end_headers()
                    streaming = True
                self.wfile.write(f'event: {kind}\ndata: {dump(data)}\n\n'.encode())
                self.wfile.flush()
            try:
                tr = run(user,'live',a,emit,env('CONFIG','baseline'),env('MOCK')=='1',start=start)
                emit('end',{k:tr[k] for k in ('id','state','config','proposal','error') if k in tr})
            finally:
                with lock:
                    active.difference_update([key,request])
                    slots.release()
        except PermissionError:
            self.reply({},403)
        except (ValueError,TypeError,KeyError) as e:
            if not streaming:
                self.reply({},409 if str(e)=='conflict' else 400)


def server(internal,port):
    s = ThreadingHTTPServer(('0.0.0.0' if dsn else '127.0.0.1',port),Handler)
    s.internal = internal
    return s


if __name__=='__main__':
    internal = sys.argv[1]=='domain'
    if not internal:
        with db() as q:
            for k,b in q('select id,body from requests').fetchall():
                tr = json.loads(b)
                if tr['state']=='running':
                    put(q,'requests',k,dict(tr,state='error',error='restart'))
    server(internal,8090 if internal else 8080).serve_forever()
