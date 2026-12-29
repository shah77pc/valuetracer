"""Command line for the standalone tracer."""
import argparse
import sys
from pathlib import Path
from .runner import run_script

def number(low):
    def parse(text):
        n=int(text)
        if n<low:raise argparse.ArgumentTypeError('Minimum is '+str(low))
        return n
    return parse

def main():
    p=argparse.ArgumentParser(prog='valuetracer',description='Trace a Python script backwards from its final output. The script runs normally, including any side effects.')
    p.add_argument('-o','--out',type=Path,help='report directory (defaults to value-trace/<script name> beside the script)')
    p.add_argument('--scope',choices=['all','packages','project'],default='all',help='which Python sources to transform, default all')
    p.add_argument('--root',type=Path,help='project root for module classification, default script directory')
    p.add_argument('--max-nodes',default=500000,type=number(100))
    p.add_argument('--fanout',default=512,type=number(4),help='maximum inputs kept per collection or operation')
    p.add_argument('--history',default=25,type=number(1),help='number of recent output calls to retain')
    p.add_argument('--open',action='store_true',help='open the offline report in the default browser')
    p.add_argument('--depth',type=number(0),help='also print the tree to stderr through this depth')
    p.add_argument('script',type=Path,help='Python entry script')
    p.add_argument('args',nargs=argparse.REMAINDER,help='unchanged script arguments')
    ns=p.parse_args()
    path=ns.script.resolve()
    if not path.is_file():p.error('No script at '+str(path))
    dest=(ns.out or path.parent/'value-trace'/path.stem).resolve()
    if path in [dest/f for f in ('index.html','trace.json','trace.txt')]:p.error('Output would overwrite the script')
    run=run_script(path,ns.args,ns.scope,ns.max_nodes,ns.fanout,ns.history,ns.root)
    from .report import build,write,lines
    report=build(run)
    html=write(report,dest)
    print(report['equations'][str(report['root'])],file=sys.stderr)
    for message in report['warnings']:print('Trace notice  '+message,file=sys.stderr)
    if ns.depth is not None:
        for line in lines(report,ns.depth):print(line,file=sys.stderr)
    print('ValueTracer  '+str(html)+'  |  '+str(len(report['nodes']))+' linked events, '+str(len(report['modules']))+' modules',file=sys.stderr)
    if ns.open:
        import webbrowser
        webbrowser.open(html.as_uri())
    return run.exitcode

if __name__=='__main__':raise SystemExit(main())

