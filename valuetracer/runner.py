"""Run a script once, instrumenting its local source and imported Python modules."""
import importlib.machinery as machinery
import os
import sys
import sysconfig
import types
import traceback
from pathlib import Path

from .instrument import compile_file
from .runtime import Scope,Stream,Trace

HERE=Path(__file__).resolve().parent
STDLIB=Path(sysconfig.get_path('stdlib')).resolve()

def family(path,root):
    if not path or path in ('frozen','built-in'):return 'interpreter'
    f=Path(path).resolve()
    if 'site-packages' in f.parts or 'dist-packages' in f.parts:return 'package'
    if f.is_relative_to(STDLIB):return 'standard library'
    if f.is_relative_to(root):return 'project'
    return 'external'

def execute_source(run,module,path,code,token):
    name=module.__name__
    scope=Scope(run,name)
    run.instrumented[name]=run.filename(path)
    module.__dict__[token]=scope
    exec(code,module.__dict__)

class Loader:
    def __init__(self,original,run,path):
        self.original=original
        self.run=run
        self.path=path
    def create_module(self,spec):
        return self.original.create_module(spec)
    def __getattr__(self,k):
        return getattr(self.original,k)
    def exec_module(self,module):
        try:
            code,token=compile_file(self.run,self.path,'_vt_scope_'+str(len(self.run.sites)))
        except (OSError,SyntaxError,ValueError,TypeError,RecursionError) as e:
            # Only failures before target execution are safe to fall back from.
            self.run.failed[module.__name__]='Could not transform source: '+str(e)[:180]
            self.original.exec_module(module)
            return
        execute_source(self.run,module,self.path,code,token)

class Finder:
    def __init__(self,run,mode):
        self.run=run
        self.mode=mode
    def find_spec(self,fullname,path=None,target=None):
        if fullname.startswith(('valuetracer.','encodings.','importlib.')):return None
        spec=machinery.PathFinder.find_spec(fullname,path,target)
        if not spec or not spec.origin or type(spec.loader) is not machinery.SourceFileLoader:
            return spec
        p=Path(spec.origin).resolve()
        if p.is_relative_to(HERE):return spec
        category=family(p,self.run.base)
        if self.mode=='project' and category!='project':return spec
        if self.mode=='packages' and category=='standard library':return spec
        spec.loader=Loader(spec.loader,self.run,p)
        return spec

def inventory(run):
    names=(set(sys.modules)-run.boot)|set(run.imports)|set(run.instrumented)|set(run.library_calls)
    rows=[]
    for name in sorted(n for n in names if n):
        obj=sys.modules.get(name)
        d=vars(obj) if isinstance(obj,types.ModuleType) else {}
        spec=d.get('__spec__')
        path=d.get('__file__') or getattr(spec,'origin',None) or ''
        if not isinstance(path,str):path=''
        if name in run.instrumented:status='Python source'
        elif name in run.failed:status='Source skipped'
        elif path.endswith(('.pyd','.so','.dll','.dylib')) or path=='built-in':status='Native'
        elif name in run.boot:status='Preloaded'
        elif path=='frozen':status='Frozen'
        else:status='Boundary'
        version=d.get('__version__')
        rows.append(dict(name=name,path=path or run.instrumented.get(name,''),category=family(path,run.base),
                         status=status,usedBy=sorted(run.imports.get(name,[])),calls=run.library_calls.get(name,0),
                         version=version if type(version) is str else '',reason=run.failed.get(name,'')))
    return rows

def run_script(path,args=(),mode='all',limit=250000,fanout=256,history=40,base=None):
    script=Path(path).resolve(strict=True)
    run=Trace(base or script.parent,limit,fanout,history)
    run.script=str(script)
    run.mode=mode
    code,token=compile_file(run,script,'_vt_scope_0')
    m=types.ModuleType('__main__')
    m.__file__=str(script)
    m.__spec__=None
    m.__package__=None
    m.__cached__=None
    m.__loader__=machinery.SourceFileLoader('__main__',str(script))
    old=(sys.modules.get('__main__'),sys.stdout,sys.argv,sys.path[:],os.getcwd(),sys.dont_write_bytecode)
    finder=Finder(run,mode)
    sys.modules['__main__']=m
    sys.path.insert(0,str(script.parent))
    sys.argv=[str(script),*args]
    sys.dont_write_bytecode=True
    sys.stdout=Stream(run,old[1])
    ix=sys.meta_path.index(machinery.PathFinder) if machinery.PathFinder in sys.meta_path else len(sys.meta_path)
    sys.meta_path.insert(ix,finder)
    run.exitcode=0
    run.error=''
    try:
        execute_source(run,m,script,code,token)
    except SystemExit as e:
        run.exitcode=e.code if type(e.code) is int else (0 if e.code is None else 1)
        if e.code is not None and type(e.code) is not int:print(e.code,file=sys.stderr)
    except Exception as exc:
        run.error=type(exc).__name__+': '+str(exc)
        run.exitcode=1
        traceback.print_exc()
    finally:
        if finder in sys.meta_path:sys.meta_path.remove(finder)
        sys.stdout=old[1]
        sys.argv=old[2]
        sys.path[:]=old[3]
        sys.dont_write_bytecode=old[5]
        if os.getcwd()!=old[4]:os.chdir(old[4])
        run.inventory=inventory(run)
        sys.modules['__main__']=old[0]
    return run

