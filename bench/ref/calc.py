import re,math
class CalcError(ValueError):
    def __init__(s,m,pos): super().__init__(m); s.pos=pos
def evaluate(s,env=None):
    env=env or {}; tk=[]; i=0
    R=re.compile(r'\s*(?:((?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)|([A-Za-z_]\w*)|([-+*/^(),]))',re.A)
    while True:
        while i<len(s) and s[i].isspace(): i+=1
        if i>=len(s): break
        m=R.match(s,i)
        if not m: tk.append(('bad',s[i],i)); break
        k=m.lastindex; tk.append((('n','id','op')[k-1],m.group(k),m.start(k))); i=m.end()
    tk.append(('end','',len(s))); p=[0]
    def pk(): return tk[p[0]]
    def nx(): t=tk[p[0]]; p[0]+=1; return t
    def err(t): raise CalcError('syntax',t[2])
    def ex(c):
        t=nx()
        if t[1]!=c or t[0]!='op': err(t)
    def add():
        v=mul()
        while pk()[0]=='op' and pk()[1] in '+-':
            o=nx()[1]; w=mul(); v=v+w if o=='+' else v-w
        return v
    def mul():
        v=un()
        while pk()[0]=='op' and pk()[1] in '*/':
            o=nx(); w=un()
            if o[1]=='*': v*=w
            else:
                if w==0: raise CalcError('div',o[2])
                v/=w
        return v
    def un():
        if pk()[0]=='op' and pk()[1] in '+-': return -un() if nx()[1]=='-' else un()
        return pw()
    def pw():
        b=at()
        if pk()[0]=='op' and pk()[1]=='^': nx(); return b**un()
        return b
    def at():
        t=nx()
        if t[0]=='n': return float(t[1])
        if t[0]=='op' and t[1]=='(':
            v=add(); ex(')'); return v
        if t[0]=='id':
            if pk()[0]=='op' and pk()[1]=='(':
                if t[1] not in ('min','max','abs','sqrt'): raise CalcError('func',t[2])
                nx(); a=[]
                if not(pk()[1]==')' and pk()[0]=='op'):
                    a.append(add())
                    while pk()[0]=='op' and pk()[1]==',': nx(); a.append(add())
                ex(')')
                if not a or (t[1] in('abs','sqrt') and len(a)!=1): raise CalcError('args',t[2])
                return {'min':min,'max':max,'abs':lambda x:abs(x[0]),'sqrt':lambda x:math.sqrt(x[0])}[t[1]](a)
            if t[1] in env: return float(env[t[1]])
            raise CalcError('name',t[2])
        err(t)
    v=add()
    if pk()[0]!='end': err(pk())
    return v
