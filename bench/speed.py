# speed.py <label> <port>: short decode-speed probe on the same prompts for every model (first request is warm-up)
import json,sys,time,urllib.request
lab,port=sys.argv[1:3];U=f'http://127.0.0.1:{port}/v1/';M=json.load(urllib.request.urlopen(U+'models',timeout=15))['data'][0]['id']
P={'code':'Write a Python class implementing an LRU cache with TTL, plus tests.','ru':'Объясни, как работает холодильник, примерно 200 слов.','uk':'Поясни, чому море солоне, приблизно 200 слів.'}
def go(q,n=350):
    b=dict(model=M,messages=[{'role':'user','content':q}],max_tokens=n,temperature=0.6,stream=True,stream_options={'include_usage':True});s=time.time();f=None;u=None
    for l in urllib.request.urlopen(urllib.request.Request(U+'chat/completions',json.dumps(b).encode(),{'Content-Type':'application/json'}),timeout=300):
        if l.startswith(b'data: {'):
            d=json.loads(l[6:]);u=d.get('usage') or u;c=(d.get('choices') or [{}])[0].get('delta') or {}
            if f is None and (c.get('content') or c.get('reasoning_content') or c.get('reasoning')): f=time.time()
    e=time.time();return u['completion_tokens']/(e-f) if u and f else 0,(f or e)-s
go('Hi',20);r={k:round(go(q)[0],1) for k,q in P.items()};print(json.dumps({'label':lab,**r,'avg':round(sum(r.values())/3,1)}))
