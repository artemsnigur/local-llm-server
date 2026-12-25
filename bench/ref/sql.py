import re
KW='select distinct from as left join on where group by having order asc desc limit offset and or not is null in like count sum avg min max'.split(); AG=('count','sum','avg','min','max')
def query(sql,tables):
    tk=[];i=0;R=re.compile(r"\s*(?:(\d+\.\d*|\.\d+|\d+)|([A-Za-z_]\w*)|('(?:[^']|'')*')|(<>|!=|<=|>=|[-+*/=<>(),.]))")
    while sql[i:].strip():
        m=R.match(sql,i)
        if not m: raise SyntaxError(i)
        k=m.lastindex;t=m.group(k)
        if k==2 and t.lower() in KW: tk.append(('k',t.lower(),m.start(k),m.end()))
        else: tk.append(('niso'[k-1],t,m.start(k),m.end()))
        i=m.end()
    tk.append(('e','',len(sql),len(sql)));p=[0]
    def isk(*w): return tk[p[0]][0] in 'ko' and tk[p[0]][1] in w
    def acc(*w):
        if isk(*w): p[0]+=1; return tk[p[0]-1][1]
    def exp(w):
        if not acc(w): raise SyntaxError(w)
    def ident():
        t=tk[p[0]]
        if t[0]!='i': raise SyntaxError(t[1])
        p[0]+=1;return t[1]
    def orx():
        e=andx()
        while acc('or'): e=('or',e,andx())
        return e
    def andx():
        e=notx()
        while acc('and'): e=('and',e,notx())
        return e
    def notx(): return ('not',notx()) if acc('not') else cmpx()
    def cmpx():
        e=add();o=acc('=','!=','<>','<','<=','>','>=')
        if o: return ('cmp',o,e,add())
        if acc('is'):
            n=acc('not');exp('null');return ('isn',e,bool(n))
        n=acc('not')
        if acc('in'):
            exp('(');L=[orx()]
            while acc(','):L.append(orx())
            exp(')');r=('in',e,L)
        elif acc('like'): r=('like',e,add())
        elif n: raise SyntaxError('not')
        else: return e
        return ('not',r) if n else r
    def add():
        e=mul()
        while isk('+','-'): e=('ar',acc('+','-'),e,mul())
        return e
    def mul():
        e=un()
        while isk('*','/'): e=('ar',acc('*','/'),e,un())
        return e
    def un():
        if acc('-'): return ('ar','-',('v',0),un())
        t=tk[p[0]]
        if t[0]=='n': p[0]+=1;return ('v',float(t[1]) if '.' in t[1] else int(t[1]))
        if t[0]=='s': p[0]+=1;return ('v',t[1][1:-1].replace("''","'"))
        if acc('null'): return ('v',None)
        if acc('('):
            e=orx();exp(')');return e
        a=acc(*AG)
        if a:
            exp('(')
            if a=='count' and acc('*'): r=('ag',a,None,False)
            else:
                d=bool(acc('distinct'));r=('ag',a,orx(),d)
            exp(')');return r
        n=ident()
        if acc('.'): return ('c',n,(ident()))
        return ('c',None,n)
    exp('select');dis=bool(acc('distinct'));items=[]
    while True:
        if acc('*'): items.append(('*',None))
        else:
            a=tk[p[0]][2];e=orx();z=tk[p[0]-1][3];nm=ident() if acc('as') else (e[2] if e[0]=='c' else sql[a:z].strip());items.append((e,nm))
        if not acc(','):break
    exp('from')
    def tab():
        n=ident();a=ident() if tk[p[0]][0]=='i' else n
        if n not in tables: raise KeyError(n)
        return a,tables[n],list(dict.fromkeys(k for r in tables[n] for k in r))
    T=[tab()];J=[]
    while isk('left','join'):
        l=bool(acc('left'));exp('join');t=tab();exp('on');T.append(t);J.append((l,t,orx()))
    wh=orx() if acc('where') else None;gb=[];hv=None;ob=[]
    if acc('group'):
        exp('by');gb.append(orx())
        while acc(','):gb.append(orx())
    if acc('having'): hv=orx()
    if acc('order'):
        exp('by')
        while True:
            e=orx();ob.append((e,acc('asc','desc')=='desc'))
            if not acc(','):break
    def num():
        t=tk[p[0]]
        if t[0]!='n' or '.' in t[1]: raise SyntaxError
        p[0]+=1;return int(t[1])
    lim=off=None
    if acc('limit'):
        lim=num()
        if acc('offset'):off=num()
    if tk[p[0]][0]!='e': raise SyntaxError(tk[p[0]][1])
    C={a:c for a,_,c in T}
    def res(q,n):
        if q is not None:
            if q not in C or n not in C[q]: raise KeyError(n)
            return q
        for a in C:
            if n in C[a]: return a
        raise KeyError(n)
    def chk(e):
        if isinstance(e,tuple):
            if e[0]=='c': res(e[1],e[2])
            else: [chk(x) for x in e[1:]]
        elif isinstance(e,list): [chk(x) for x in e]
    for e,_ in items:
        if e!='*': chk(e)
    chk([wh,gb,hv]+[j[2] for j in J])
    def ev(e,r,g=None):
        o=e[0]
        if o=='v':return e[1]
        if o=='c':return r[res(e[1],e[2])].get(e[2]) if r else None
        if o=='ag':
            if e[2] is None:return len(g)
            v=[x for x in (ev(e[2],q) for q in g) if x is not None]
            if e[3]:v=list(dict.fromkeys(v))
            if e[1]=='count':return len(v)
            if not v:return None
            return {'sum':sum,'min':min,'max':max,'avg':lambda x:sum(x)/len(x)}[e[1]](v)
        if o=='and':
            a,b=ev(e[1],r,g),ev(e[2],r,g)
            return False if a is False or b is False else None if a is None or b is None else bool(a and b)
        if o=='or':
            a,b=ev(e[1],r,g),ev(e[2],r,g)
            return True if a or b else None if a is None or b is None else False
        if o=='not':
            a=ev(e[1],r,g);return None if a is None else not a
        if o=='isn':return (ev(e[1],r,g) is None)!=e[2]
        if o=='in':
            a=ev(e[1],r,g);L=[ev(x,r,g) for x in e[2]]
            if a is None:return None
            return True if a in [x for x in L if x is not None] else None if None in L else False
        a,b=ev(e[-2],r,g),ev(e[-1],r,g)
        if a is None or b is None:return None
        if o=='like':return re.fullmatch(''.join('.*' if c=='%' else '.' if c=='_' else re.escape(c) for c in b),a,re.S) is not None
        if o=='ar':return a+b if e[1]=='+' else a-b if e[1]=='-' else a*b if e[1]=='*' else (a/b if b else None)
        return {'=':a==b,'!=':a!=b,'<>':a!=b}[e[1]] if e[1] in('=','!=','<>') else {'<':a<b,'<=':a<=b,'>':a>b,'>=':a>=b}[e[1]]
    rows=[{T[0][0]:r} for r in T[0][1]]
    for l,(a,data,_),on in J:
        n=[]
        for r in rows:
            h=[x for x in ({**r,a:d} for d in data) if ev(on,x) is True]
            n+=h or ([{**r,a:{}}] if l else [])
        rows=n
    if wh:rows=[r for r in rows if ev(wh,r) is True]
    def hasag(e): return isinstance(e,(tuple,list)) and ((len(e)>0 and e[0]=='ag') or any(hasag(x) for x in e))
    if gb:
        G={}
        for r in rows:G.setdefault(tuple(ev(e,r) for e in gb),[]).append(r)
        gs=[(g[0],g) for g in G.values()]
    elif hasag([e for e,_ in items]) or hasag(hv) or hasag([e for e,_ in ob]): gs=[(rows[0] if rows else None,rows)]
    else: gs=[(r,[r]) for r in rows]
    if hv:gs=[x for x in gs if ev(hv,*x) is True]
    out=[]
    for r,g in gs:
        d={}
        for e,n in items:
            if e=='*':
                for a in C:
                    for c in C[a]:d[c]=(r or {}).get(a,{}).get(c)
            else:d[n]=ev(e,r,g)
        out.append((d,r,g))
    if dis:
        s=[];q=[]
        for x in out:
            if x[0] not in s:s.append(x[0]);q.append(x)
        out=q
    al={n for e,n in items if e!='*'}
    for e,ds in reversed(ob):
        f=(lambda x,e=e:x[0][e[2]]) if e[0]=='c' and e[1] is None and e[2] in al else (lambda x,e=e:ev(e,x[1],x[2]))
        out.sort(key=lambda x:((f(x) is not None),f(x) if f(x) is not None else 0),reverse=ds)
    out=[x[0] for x in out][off or 0:]
    return out if lim is None else out[:lim]
