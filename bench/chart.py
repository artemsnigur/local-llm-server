# Draws docs/images/coding.svg from results/runs.csv. One dot = one attempt at all 5 tasks.
import csv,os,collections
os.chdir(os.path.dirname(os.path.abspath(__file__))+'/..')
ROWS=[('mistral-abiray','Mistral 5 Nano, Abiray'),('mistral-chips-ultra','Mistral 5 Nano, CHiPS-Ultra'),('qwen4-heretic','Qwen4 35B, Heretic'),('qwen4-small','Qwen4 35B, small file')]
COL={24000:'#f47230',48000:'#257de0'}; INK,GREY,GRID='#191919','#666666','#e4e4e4'
got=collections.Counter()
for r in csv.DictReader(open('results/runs.csv')):
    if r['part']=='code': got[r['model'],int(r['max_tokens']),r['attempt']]+=int(r['passed'])
W,H,L,R,TOP,STEP=760,352,215,30,92,50
x=lambda v:L+(W-L-R)*v/71
o=[f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="system-ui,-apple-system,Segoe UI,Helvetica,Arial,sans-serif" font-size="13" fill="{INK}" role="img" aria-label="Hidden tests passed out of 71, per model and output limit">',
 f'<rect width="{W}" height="{H}" fill="#ffffff"/>',f'<text x="20" y="28" font-size="16" font-weight="600">Hidden tests passed, out of 71</text>',
 f'<text x="20" y="50" fill="{GREY}">Each dot is one attempt at 5 Python tasks. The limit counts thinking and answer together.</text>']
for i,(k,t) in enumerate([(24000,'limit 24,000 tokens'),(48000,'limit 48,000 tokens')]):
    o.append(f'<circle cx="{L+6+i*170}" cy="70" r="6" fill="{COL[k]}"/><text x="{L+18+i*170}" y="74.5" fill="{GREY}">{t}</text>')
bottom=TOP+STEP*len(ROWS)
for v in (0,10,20,30,40,50,60,71): o.append(f'<line x1="{x(v):.1f}" x2="{x(v):.1f}" y1="{TOP}" y2="{bottom}" stroke="{GRID}"/><text x="{x(v):.1f}" y="{bottom+19}" text-anchor="middle" fill="{GREY}">{v}</text>')
for i,(m,name) in enumerate(ROWS):
    y=TOP+STEP*i+STEP/2+6; o.append(f'<text x="{L-16}" y="{y+4.5}" text-anchor="end">{name}</text>')
    for lim,c in COL.items():
        p=sorted(n for (a,b,_),n in got.items() if (a,b)==(m,lim))
        if not p: continue
        if p[1]-p[0]>0: o.append(f'<line x1="{x(p[0]):.1f}" x2="{x(p[1]):.1f}" y1="{y}" y2="{y}" stroke="{c}" stroke-width="2"/>')
        for v in p: o.append(f'<circle cx="{x(v):.1f}" cy="{y}" r="6" fill="{c}" stroke="#ffffff" stroke-width="2"/>')
        o.append(f'<text x="{(x(p[0])+x(p[1]))/2:.1f}" y="{y-12}" text-anchor="middle">{p[0]}, {p[1]}</text>')
o.append(f'<text x="20" y="{H-12}" fill="{GREY}">CHiPS-Ultra was not repeated with the higher limit; the small file was not run with the lower one.</text></svg>')
os.makedirs('docs/images',exist_ok=True); open('docs/images/coding.svg','w').write('\n'.join(o)+'\n')
