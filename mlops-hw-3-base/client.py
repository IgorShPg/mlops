import os,sys,json,uuid,urllib.request as http

op,*args = sys.argv[1:]
headers = {'Authorization':'Bearer '+os.environ[os.getenv('USER_ID','alice').upper()]}
url = os.getenv('APP','http://localhost:8080')
if op=='trace':
    print(http.urlopen(http.Request(url+'/trace/'+args[0],headers=headers)).read().decode())
    sys.exit()
data = dict(operation=op,session=os.getenv('SESSION','s1'),idempotency_key=os.getenv('KEY',uuid.uuid4().hex))
if op=='message':
    data['text'] = ' '.join(args)
elif op=='confirm_proposal':
    data['proposal'] = args[0]
else:
    data['memory_key'] = args[0]
    if op!='delete_memory':
        data['value'] = ' '.join(args[1:])
with http.urlopen(http.Request(url+'/chat',json.dumps(data).encode(),headers)) as r:
    for line in r:
        if line.startswith(b'data:'):
            print(json.loads(line[5:]),end='',flush=True)
    print()
