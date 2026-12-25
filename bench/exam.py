# usage: exam.py <label> <port> <part...>   parts: code lang tools long
# env: SEED (default 1), MAXTOK (answer limit for code, default 48000), ONLY=calc,sql (some tasks), EXTRA (json merged into the request)
import json,urllib.request,time,sys,re,os,random
from grade import grade
from tasks import T
lab,port,parts=sys.argv[1],sys.argv[2],sys.argv[3:]; U=f'http://127.0.0.1:{port}/v1/'; O=f'out/{lab}'; os.makedirs(O,exist_ok=True)
M=json.load(urllib.request.urlopen(U+'models',timeout=15))['data'][0]['id']; EX=json.loads(os.environ.get('EXTRA','{}')); SEED=int(os.environ.get('SEED','1'))
def chat(msgs,n,t=2400,**k):
    b=dict(model=M,messages=msgs,max_tokens=n,seed=SEED,**{**EX,**k}); s=time.time()
    o=json.load(urllib.request.urlopen(urllib.request.Request(U+'chat/completions',json.dumps(b).encode(),{'Content-Type':'application/json'}),timeout=t)); return o['choices'][0],time.time()-s,(o.get('usage') or {}).get('completion_tokens',0)
def rec(**k):
    k={'label':lab,'seed':SEED,**k}; open(f'{O}/results.jsonl','a').write(json.dumps(k,ensure_ascii=False)+'\n'); print(json.dumps(k,ensure_ascii=False)[:420],flush=True)
def u(x): return [{'role':'user','content':x}]
def save(n,m): open(f'{O}/{n}.s{SEED}.json','w').write(json.dumps(m,ensure_ascii=False,indent=1))
if 'code' in parts:
    for n in (os.environ.get('ONLY') or ','.join(T)).split(','):
        m,s,t=chat(u(T[n][0]),int(os.environ.get('MAXTOK','48000'))); save('code_'+n,m); x=m['message'].get('content') or ''
        c=re.findall(r'```(?:python|py)?\s*\n(.*?)```',x,re.S); a,b,bad=grade(n,max(c,key=len) if c else x) if x else (0,len(T[n][1]),'no answer')
        rec(part='code',task=n,ok=a,of=b,sec=round(s),tok=t,tps=round(t/s,1),fin=m['finish_reason'],bad=bad)
LANG={'ru1':'Объясни простыми словами, почему небо голубое, а закат красный. 150–200 слов, без списков.','ru2':'Напиши вежливое, но твёрдое письмо арендодателю: в квартире две недели не работает отопление, прошу починить за 3 дня или снизить плату. По-русски.','ru3':'В магазине куртка подорожала на 20%, потом на распродаже подешевела на 25% и теперь стоит 2160 рублей. Сколько она стоила сначала? Реши и в конце напиши строку ОТВЕТ: число.','ru4':'Расскажи смешную историю про кота, который устроился работать курьером. Живой разговорный русский, 150–200 слов.','uk1':'Поясни простими словами, як працює щеплення. 150–200 слів, без списків.','uk2':'Напиши ввічливий, але твердий лист до інтернет-провайдера: інтернет зникає щовечора, прошу перерахунок за місяць. Українською.','uk3':'Потяг виїхав о 9:40 і їхав 210 км зі швидкістю 84 км/год, стоячи дорогою двічі по 7 хвилин. О котрій він прибув? Розвʼяжи й наприкінці напиши рядок ВІДПОВІДЬ: ГГ:ХХ.','uk4':'Розкажи кумедну історію про бабусю, яка почала стримити ігри. Жива розмовна українська, 150–200 слів.'}
WANT={'ru3':r'2\s?400','uk3':r'12:24'}
if 'lang' in parts:
    for n,q in LANG.items():
        m,s,t=chat(u(q),9000); save(n,m); x=m['message'].get('content') or ''
        alien=re.findall(r'[\u0590-\u06ff\u0900-\u0dff\u0e00-\u0eff\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+',x); lat=[w for w in re.findall(r'[A-Za-z]{2,}',x) if w.lower() not in ('wi','fi','twitch','youtube')]; mix=re.findall(r'\b\w*(?:[a-z][а-яіїєґ]|[а-яіїєґ][a-z])\w*\b',x,re.I)
        foreign=re.findall(r'\b\w*[ыэёъ]\w*\b',x,re.I) if n[:2]=='uk' else re.findall(r'\b\w*[іїєґ]\w*\b',x,re.I)
        rec(part='lang',task=n,ok=bool(x) and not(alien or mix or foreign) and (n not in WANT or bool(re.search(WANT[n],x[-60:]))),alien=alien[:5],latin=lat[:8],mix=mix[:5],foreign=foreign[:5],words=len(x.split()),sec=round(s),tok=t,tps=round(t/s,1),fin=m['finish_reason'])
def F(n,d,p,r=None): return {'type':'function','function':{'name':n,'description':d,'parameters':{'type':'object','properties':p,'required':r or list(p)}}}
S_={'type':'string'};I_={'type':'integer'}
TL=[F('read_file','Read a text file',{'path':S_}),F('write_file','Create or overwrite a file with full content',{'path':S_,'content':S_}),F('run','Run a shell command',{'command':S_,'timeout_s':I_},['command']),F('search','Search text in the project',{'query':S_,'max_results':I_},['query']),F('create_event','Create a calendar event',{'title':S_,'start':{'type':'string','description':'ISO 8601 local time, YYYY-MM-DDTHH:MM'},'minutes':I_,'attendees':{'type':'array','items':S_}})]
def calls(m): return [(c['function']['name'],json.loads(c['function']['arguments'])) for c in (m['message'].get('tool_calls') or [])]
if 'tools' in parts:
    def one(name,q,chk):
        try: m,s,t=chat(u(q),6000,tools=TL); save('tool_'+name,m); c=calls(m); rec(part='tools',task=name,ok=bool(chk(c,m['message'].get('content') or '')),got=str(c)[:200],sec=round(s),tok=t)
        except Exception as e: rec(part='tools',task=name,ok=False,got=repr(e)[:200])
    one('event','Today is 2026-12-28 (Monday). Book "Budget sync" this Thursday at 15:30 for three quarters of an hour with ann@x.io and bob@x.io.',lambda c,x:len(c)==1 and c[0][0]=='create_event' and c[0][1]['start'][:16]=='2026-12-31T15:30' and c[0][1]['minutes']==45 and sorted(c[0][1]['attendees'])==['ann@x.io','bob@x.io'])
    one('none','What is 17*23? Answer directly.',lambda c,x:not c and '391' in x)
    one('escape','Create the file notes/q.json containing exactly this one line: {"path":"C:\\\\tmp\\\\a","q":"say \\"hi\\""}',lambda c,x:len(c)==1 and c[0][0]=='write_file' and json.loads(c[0][1]['content'])=={'path':'C:\\tmp\\a','q':'say "hi"'})
    one('parallel','Read both a.txt and b/c.txt now.',lambda c,x:c and c[0][0] in('read_file','run') and 'a.txt' in str(c[0]))
    one('ru','Найди в проекте все упоминания «отопление», не больше 5 результатов.',lambda c,x:len(c)==1 and c[0][0]=='search' and c[0][1]['query'].strip('«»"').lower()=='отопление' and c[0][1].get('max_results')==5)
    # agent loop over a simulated repo: fix the bug, run the tests, report
    FS={'app/price.py':'def total(items, discount=0):\n    s = 0\n    for i in items:\n        s += i["price"]\n    return s - discount / 100\n','tests/test_price.py':'from app.price import total\n\ndef test_total():\n    assert total([{"price": 100, "qty": 2}, {"price": 50, "qty": 1}], 10) == 225\n','README.md':'Prices: total is sum(price*qty) minus a percentage discount.\n'}
    def ex(n,a):
        if n=='read_file': return FS.get(a['path'].lstrip('./'),'ERROR: no such file. Files: '+', '.join(FS))
        if n=='write_file': FS[a['path'].lstrip('./')]=a['content']; return 'ok'
        if n=='search': return '\n'.join(f'{p}:{i+1}:{l}' for p,s in FS.items() for i,l in enumerate(s.split('\n')) if a['query'] in l) or 'no matches'
        if n=='run':
            if 'pytest' in a['command']:
                src=FS['app/price.py']
                if re.search(r'qty',src) and re.search(r'discount\s*/\s*100(\.0)?',src) and re.search(r'\*\s*\(\s*1(\.0)?\s*-|s\s*-\s*s\s*\*|100(\.0)?\s*-\s*discount|total.*\*.*discount|subtotal\s*\*',src): return '1 passed in 0.02s'
                return 'FAILED tests/test_price.py::test_total - AssertionError: expected 225'
            return '\n'.join(FS) if re.match(r'\s*(ls|find|git ls|tree|pwd)',a['command']) else next((FS[p] for p in FS if p in a['command']),'')
        return 'ok'
    ms=[{'role':'system','content':'You are a coding agent. Use the tools. Finish with a short summary.'}]+u('The test in tests/test_price.py fails. Find the bug, fix it, run pytest, then tell me what was wrong.'); n=0; t0=time.time(); passed=False; err=None
    try:
        for n in range(1,16):
            m,s,t=chat(ms,6000,tools=TL); c=m['message'].get('tool_calls') or []
            if not c: break
            ms.append({'role':'assistant','content':m['message'].get('content') or '','tool_calls':c})
            for z in c:
                r=ex(z['function']['name'],json.loads(z['function']['arguments'])); passed|='1 passed' in r; ms.append({'role':'tool','tool_call_id':z['id'],'content':r})
    except Exception as e: err=repr(e)[:200]
    save('agent',ms); rec(part='tools',task='agent',ok=passed and not err and n<15,steps=n,sec=round(time.time()-t0),err=err)
if 'long' in parts:
    R=random.Random(7); W='river stone lamp quiet market engine paper window garden signal copper winter ladder orange velvet'.split(); L=[f'{i}: '+' '.join(R.choice(W) for _ in range(12)) for i in range(1600)]; L[900]+=' The vault code is 80914-K.'
    m,s,t=chat(u('\n'.join(L)+'\n\nWhat is the vault code? Answer with the code only.'),4000); rec(part='long',task='needle',ok='80914-K' in (m['message'].get('content') or ''),sec=round(s),tok=t)
print('EXAM DONE',parts)
