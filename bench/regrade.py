# Runs the hidden tests again on the reference solutions and on every saved answer, and compares with results/runs.csv.
import csv,os,sys
from concurrent.futures import ThreadPoolExecutor
os.chdir(os.path.dirname(os.path.abspath(__file__)))
from grade import grade
from tasks import T
jobs=[('reference',n,'',f'ref/{n}.py',len(T[n][1])) for n in T]
jobs+=[(r['run'],r['task'],r['attempt'],f"../results/answers/{r['run']}/{r['task']}.{r['attempt']}.py",int(r['passed'])) for r in csv.DictReader(open('../results/runs.csv')) if r['part']=='code']
with ThreadPoolExecutor(3) as ex: got=list(ex.map(lambda j:grade(j[1],open(j[3]).read())[0],jobs))
diff=[(j[:3],'saved',j[4],'now',g) for j,g in zip(jobs,got) if g!=j[4]]
total={}
for j,g in zip(jobs,got): total.setdefault((j[0],j[2]),[0,0]); total[j[0],j[2]][0]+=g; total[j[0],j[2]][1]+=len(T[j[1]][1])
for (run,a),(g,n) in sorted(total.items()): print(f'{run:28}{("attempt "+a) if a else "":12}{g}/{n}')
print('different from the saved score:',diff or 'none'); sys.exit(bool(diff))
