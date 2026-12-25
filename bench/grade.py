# grade(name, code) -> (passed, total, failures). Runs untrusted code under Seatbelt: no network, no writes, no reads of the home folder.
import subprocess,tempfile,os,shutil
from tasks import T,PRE
PY=os.environ.get('BENCH_PYTHON') or shutil.which('python3.11') or '/usr/bin/python3'   # must not live under /Users: the sandbox hides it
SB='(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (literal "/dev/null"))(deny file-read* (subpath "/Users"))(deny process-fork)'
def grade(name,code):
    d=tempfile.mkdtemp(dir=os.environ.get('TMPDIR','/private/tmp')); f=d+'/m.py'
    runner="import sys\nsrc=open(sys.argv[1]).read();pre,t=open(sys.argv[2]).read().split('\\0')\ng={'__name__':'m'}\nexec(compile(src,'m','exec'),g);exec(pre,g);exec(compile(t,'t','exec'),g)\n"
    open(f,'w').write(code); open(d+'/r.py','w').write(runner); ok=0; bad=[]
    for i,t in enumerate(T[name][1]):
        open(d+f'/t{i}','w').write(PRE[name]+'\0'+t)
        try:
            p=subprocess.run(['sandbox-exec','-p',SB,PY,'-I',d+'/r.py',f,d+f'/t{i}'],capture_output=True,text=True,timeout=15,cwd='/')
            if p.returncode==0: ok+=1
            else: bad.append((i,(p.stderr.strip().split('\n') or [''])[-1][:140]))
        except subprocess.TimeoutExpired: bad.append((i,'TIMEOUT'))
    return ok,len(T[name][1]),bad
if __name__=='__main__':
    for n in T:
        p=f'ref/{n}.py'
        if os.path.exists(p): print(n,grade(n,open(p).read()))
