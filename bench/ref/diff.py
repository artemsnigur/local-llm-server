def diff(a,b):
    n,m=len(a),len(b); v={1:0}; tr=[]
    for d in range(n+m+1):
        tr.append(dict(v)); done=False
        for k in range(-d,d+1,2):
            x=v[k+1] if k==-d or (k!=d and v.get(k-1,-1)<v.get(k+1,-1)) else v[k-1]+1
            y=x-k
            while x<n and y<m and a[x]==b[y]: x+=1;y+=1
            v[k]=x
            if x>=n and y>=m: done=True;break
        if done: break
    x,y=n,m; o=[]
    for d in range(len(tr)-1,-1,-1):
        v=tr[d];k=x-y; pk=k+1 if k==-d or (k!=d and v.get(k-1,-1)<v.get(k+1,-1)) else k-1
        px=v[pk];py=px-pk
        while x>max(px,0) and y>max(py,0) and x>0 and y>0 and a[x-1]==b[y-1] and (x>px and y>py): o.append((' ',a[x-1]));x-=1;y-=1
        if d>0:
            if x==px: o.append(('+',b[y-1]));y-=1
            else: o.append(('-',a[x-1]));x-=1
    o.reverse(); r=[];D=[];A=[]
    for e in o+[None]:
        if e and e[0]=='-':D.append(e)
        elif e and e[0]=='+':A.append(e)
        else:
            r+=D+A;D=[];A=[]
            if e:r.append(e)
    return r
def apply(a,s):
    i=0;r=[]
    for o,l in s:
        if o=='+': r.append(l);continue
        if i>=len(a) or a[i]!=l: raise ValueError
        i+=1
        if o==' ':r.append(l)
    if i!=len(a): raise ValueError
    return r
def unified(a,b,context=3):
    s=diff(a,b); ch=[i for i,e in enumerate(s) if e[0]!=' ']; g=[]
    for i in ch:
        if g and i-g[-1][1]-1<=2*context: g[-1][1]=i
        else: g.append([i,i])
    out=[]
    for x,y in g:
        x=max(0,x-context);y=min(len(s),y+context+1); e=s[x:y]
        p=sum(o!='+' for o,_ in s[:x]);q=sum(o!='-' for o,_ in s[:x]);la=sum(o!='+' for o,_ in e);lb=sum(o!='-' for o,_ in e)
        out.append((p+(la>0),la,q+(lb>0),lb,e))
    return out
