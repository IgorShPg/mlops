from agent import *

print(http.urlopen('http://localhost:8080/health',timeout=6).read().decode())
if not env('OPENAI_API_KEY'):
    print('LLM: no key')
else:
    try:
        url = env('LLM_URL','https://api.openai.com/v1/chat/completions').split('/chat/completions')[0]
        req = http.Request(url+'/models/'+cfg['model'],headers={'Authorization':'Bearer '+env('OPENAI_API_KEY')})
        print('LLM metadata:',http.urlopen(req,timeout=6).status)
    except OSError as e:
        print('LLM unavailable:',getattr(e,'code',type(e).__name__))
