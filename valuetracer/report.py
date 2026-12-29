"""Slice the executed graph backwards from the last visible result."""
import json
from pathlib import Path
from collections import deque

def build(run):
    outputs=list(reversed(run.outputs))
    files=list(reversed(run.files))
    roots=outputs+files
    automatic='stdout' if outputs else 'file' if files else 'expression'
    if not roots and run.fallback:roots=[run.fallback]
    if not roots:
        roots=[run.node(0,None,'unavailable',label='No captured result',
                        text=run.error or 'No Python output or final value observed.')]
        automatic='unavailable'
    records={}
    frontier=deque((v.id,0) for v in roots)
    missing=0
    while frontier:
        i,depth=frontier.popleft()
        if i in records:continue
        if i not in run.nodes:
            missing+=1
            records[i]=dict(id=i,depth=depth,kind='limit',value='Unavailable',scope='',label='Earlier event',
                            expr='',line=0,col=0,file='',parents=[],note='Discarded after the event limit. Increase --max-nodes.')
            continue
        v=run.nodes[i].copy()
        m=run.sites[v.pop('site')]
        v.update(depth=depth,**{k:m[k] for k in ('file','line','col','expr')})
        v['parents']=[[str(role),j] for role,j in v['parents']]
        records[i]=v
        frontier.extend((j,depth+1) for _,j in v['parents'])
    if missing:run.warn(str(missing)+' source events fell outside the retained history. Raise --max-nodes.')
    if any('Raise --fanout' in n.get('note','') or 'fanout limit' in n.get('note','') for n in records.values()):run.warn('A linked collection was summarized. Raise --fanout for more individual items.')
    if run.failed:run.warn('Some source modules could not be transformed. See Libraries for details.')
    if run.error:run.warn('The program raised '+run.error)
    if run.exitcode and not run.error:run.warn('The script exited with status '+str(run.exitcode)+'.')
    return dict(schema='value-trace/1',script=run.script,base=str(run.base),python=__import__('sys').version.split()[0],
                root=roots[0].id,automatic=automatic,roots=[s.id for s in roots],
                nodes=records,modules=run.inventory,mode=run.mode,
                observations=run.sequence,exitcode=run.exitcode,warnings=run.warnings,
                clipped=missing,fanout=run.fanout,limit=run.limit,eventsReleased=run.lost,itemsOmittedDuringRun=run.omitted)

def lines(report,max_depth=None):
    nodes=report['nodes']
    pending=[(report['root'],0,'result')]
    seen=set()
    while pending:
        i,level,edge=pending.pop()
        v=nodes[i]
        pad='  '*min(40,level)
        text=v['value'].replace('\n','\\n')
        expr=' '.join(v['expr'].split())
        label=' '.join(v['label'].split())
        if i in seen:
            yield f"{pad}[{level}] {edge} -> #{i}   {text}"
            continue
        seen.add(i)
        source=(f"  ({v['file']}:{v['line']})" if v['file'] else '')
        yield f"{pad}[{level}] {edge}  {label} = {text}  #{i}  {v['kind']}{source}"
        if expr and expr!=label:yield f"{pad}    {expr}"
        if v.get('formula'):yield f"{pad}    {v['formula']} = {text}"
        if v.get('note'):yield f"{pad}    {v['note']}"
        if max_depth is None or level<max_depth:
            pending.extend((n,level+1,k) for k,n in reversed(v['parents']))

def write(report,out):
    out=Path(out)
    out.mkdir(exist_ok=True,parents=True)
    from .equation import one_line
    report['equations']={str(i):one_line(report['nodes'],i) for i in report['roots']}
    equation=report['equations'][str(report['root'])]
    serialized=json.dumps(report,ensure_ascii=True,allow_nan=False,separators=(',',':'))
    from importlib.resources import files
    template=files('valuetracer').joinpath('viewer.html').read_text(encoding='utf-8-sig')
    # Keep all program data in an inert JSON element. Even a literal ending a
    # script tag in the original output must render as text.
    safe=serialized.replace('<',r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026')
    full=template.replace('%%TRACE_DATA%%',safe)
    texts=[equation,'','Program  '+report['script'],'Source  '+report['automatic'],
           'Depth zero is the observed result. Repeated event IDs refer to the same execution.',
           *report['warnings'],'',*lines(report),'','Imported modules']
    for row in report['modules']:
        texts.append('  '.join((row['name'],row['status'],row['path'])))
    for name,raw in (('equation.txt',equation+'\n'),('trace.json',serialized),('trace.txt','\n'.join(texts)+'\n'),('index.html',full)):
        temp=out/(name+'.tmp')
        temp.write_text(raw,encoding='utf-8',errors='backslashreplace')
        temp.replace(out/name)
    return out/'index.html'

