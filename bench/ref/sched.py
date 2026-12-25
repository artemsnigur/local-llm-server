import asyncio,heapq,itertools
class Pool:
    def __init__(s,limit): s.l=limit;s.r=0;s.q=[];s.c=itertools.count();s.k={};s.closed=False;s.t=set()
    @property
    def running(s): return s.r
    async def run(s,f,*,key=None,priority=0,timeout=None,retries=0):
        if s.closed: raise RuntimeError('closed')
        j=s.k.get(key) if key is not None else None
        if j is None:
            j=dict(f=f,key=key,to=timeout,re=retries,fut=asyncio.get_running_loop().create_future(),n=0,task=None,dead=False)
            if key is not None:s.k[key]=j
            heapq.heappush(s.q,(-priority,next(s.c),j));s._go()
        j['n']+=1
        try: return await asyncio.shield(j['fut'])
        except asyncio.CancelledError:
            j['n']-=1
            if j['n']==0 and not j['fut'].done():
                j['dead']=True;s._un(j)
                if j['task']:
                    j['task'].cancel()
                j['fut'].cancel()
            raise
        except BaseException: raise
    def _un(s,j):
        if j['key'] is not None and s.k.get(j['key']) is j: del s.k[j['key']]
    def _go(s):
        while s.r<s.l and s.q:
            j=heapq.heappop(s.q)[2]
            if j['dead']:continue
            s.r+=1;j['task']=asyncio.ensure_future(s._ex(j));s.t.add(j['task']);j['task'].add_done_callback(s.t.discard)
    async def _ex(s,j):
        res=exc=None
        try:
            for a in range(j['re']+1):
                try:
                    res=await (asyncio.wait_for(j['f'](),j['to']) if j['to'] is not None else j['f']());exc=None;break
                except Exception as e: exc=e
        except asyncio.CancelledError as e: exc=e
        finally:
            s.r-=1;s._un(j)
            if not j['fut'].done():
                if exc is None:j['fut'].set_result(res)
                elif isinstance(exc,asyncio.CancelledError):j['fut'].cancel()
                else:j['fut'].set_exception(exc)
            s._go()
    async def close(s):
        s.closed=True
        for _,_,j in s.q:
            if not j['dead']:
                s._un(j);j['fut'].set_exception(RuntimeError('closed'));j['dead']=True
        s.q=[]
        if s.t: await asyncio.gather(*list(s.t),return_exceptions=True)
