from datetime import datetime,timedelta
MN='jan feb mar apr may jun jul aug sep oct nov dec'.split(); DN='sun mon tue wed thu fri sat'.split()
def fld(f,lo,hi,names=None,base=0):
    def num(x):
        if names and x.lower() in names: return names.index(x.lower())+base
        if not x.isdigit(): raise ValueError(f)
        v=int(x)
        if not lo<=v<=hi: raise ValueError(f)
        return v
    r=set()
    for p in f.split(','):
        b,s,st=p.partition('/')
        if s and (not st.isdigit() or int(st)==0): raise ValueError(f)
        st=int(st) if s else 1
        if b=='*': a,z=lo,hi
        elif '-' in b: x,y=b.split('-',1); a,z=num(x),num(y)
        else:
            a=z=num(b)
            if s: z=hi
        if a>z: raise ValueError(f)
        r.update(range(a,z+1,st))
    return r
def next_run(expr,after):
    F=expr.split()
    if len(F)!=5: raise ValueError(expr)
    mi=sorted(fld(F[0],0,59)); h=sorted(fld(F[1],0,23)); dm=fld(F[2],1,31); mo=fld(F[3],1,12,MN,1); dw={x%7 for x in fld(F[4],0,7,DN)}
    both=F[2][0]!='*' and F[4][0]!='*'; t=after.replace(second=0,microsecond=0)+timedelta(minutes=1); d=t.date()
    for k in range(366*8+2):
        q=d+timedelta(days=k); a=q.day in dm; b=(q.isoweekday()%7) in dw
        if q.month in mo and ((a or b) if both else (a and b)):
            for x in h:
                for y in mi:
                    c=datetime(q.year,q.month,q.day,x,y)
                    if c>=t: return c
    raise ValueError('never')
