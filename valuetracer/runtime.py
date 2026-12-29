"""Execution-local data flow. Observer methods always return the program's original values."""
import importlib.util
import sys
import types
import weakref
from collections import deque
from pathlib import Path

MISSING=object()
SCALAR=(int,float,bool,str,bytes,complex,type(None))
OPS={'Add':'+','Sub':'-','Mult':'*','MatMult':'@','Div':'/','FloorDiv':'//','Mod':'%',
     'Pow':'**','LShift':'<<','RShift':'>>','BitOr':'|','BitXor':'^','BitAnd':'&',
     'UAdd':'+','USub':'-','Not':'not ','Invert':'~'}

def short(t,n=300):
    return t if len(t)<=n else t[:n-3]+'...'

def show(v,level=0):
    """Do not invoke arbitrary repr, property, comparison, or iteration methods."""
    t=type(v)
    if v is MISSING:return '<unavailable>'
    if t in SCALAR:
        if t is int and v.bit_length()>11000:return '<integer, %d bits>'%v.bit_length()
        if t in (str,bytes) and len(v)>220:return repr(v[:217])+'...'
        return repr(v)
    if t is range:return repr(v)
    if t is types.ModuleType:return '<module '+v.__name__+'>'
    if t in (types.FunctionType,types.BuiltinFunctionType,types.MethodType):
        return '<'+v.__qualname__+'>'
    if t in (dict,list,tuple,set,frozenset):
        if level or len(v)>8:return '<%s, %d items>'%(t.__name__,len(v))
        if t is dict:return short('{'+', '.join(show(a,1)+': '+show(b,1) for a,b in v.items())+'}')
        l,r=('(',')') if t is tuple else ('[',']') if t is list else ('{','}')
        return short(l+', '.join(show(z,1) for z in v)+r)
    module=t.__module__
    if module=='numpy':
        if t.__name__=='ndarray':
            return 'ndarray'+str(v.shape)+' '+str(v.dtype)+((' '+show(v.tolist())) if v.size<=8 and not v.dtype.hasobject else '')
        if t.__name__.startswith(('float','int','uint','bool','complex')):return str(v)
    if module in ('decimal','fractions','pathlib','pathlib._local'):return str(v)
    return '<'+module+'.'+t.__qualname__+'>'

def key(v):
    if type(v) in SCALAR:return v
    if type(v) is tuple and len(v)<12 and all(type(i) in SCALAR for i in v):return v
    return MISSING

class Signal:
    __slots__=('id','raw','ident','fields','items','module','text')
    def __init__(self,ix,v,text):
        self.id=ix
        self.raw=key(v)
        self.ident=id(v)
        self.fields=None
        self.items=None
        self.module=v.__name__ if type(v) is types.ModuleType else None
        self.text=text
    def alias(self,source):
        if source:
            self.fields=source.fields
            self.items=source.items
            self.module=source.module
        return self

class Call:
    __slots__=('s','caller','previous','args','ret','name','module','bound','lines','receiver',
               'yields','code','type','file','results','callee')
    def __init__(self,s,caller,prev,func):
        self.s=s
        self.caller=caller
        self.previous=prev
        self.args=[]
        self.ret=None
        self.lines=[]
        self.yields=[]
        self.results=[]
        self.callee=False
        self.name=''
        self.module=''
        self.type=type(func)
        self.bound=False
        self.receiver=None
        self.code=None
        self.file=None
        if self.type in (types.FunctionType,types.MethodType,types.BuiltinFunctionType,types.BuiltinMethodType):
            self.name=func.__name__
            self.module=func.__module__ or ''
            self.bound=self.type is types.MethodType
            if self.type in (types.FunctionType,types.MethodType):
                self.code=func.__code__
                self.file=self.code.co_filename
        elif self.type is type:
            self.name=func.__name__
            self.module=func.__module__
        else:
            self.name=self.type.__name__
            self.module=self.type.__module__

class Trace:
    def __init__(self,base,limit=250000,fanout=256,history=40):
        self.base=Path(base).resolve()
        self.limit=limit
        self.fanout=fanout
        self.sites=[{'file':'<runtime>','line':0,'col':0,'expr':'','kind':'external','inputs':[],'guards':()}]
        self.nodes={}
        self.sequence=0
        self.outputs=deque(maxlen=history)
        self.files=deque(maxlen=history)
        self.fallback=None
        self.pending={}
        self.deferred={}
        self.modules={}
        self.attributes={}
        self.imports={}
        self.instrumented={}
        self.warnings=[]
        self.failed={}
        self.lost=0
        self.scopes=weakref.WeakSet()
        self.clipped_items=set()
        self.omitted=0
        self.script=''
        self.boot=set(sys.modules)
        self.library_calls={}
    def filename(self,path):
        p=Path(path).resolve()
        return str(p.relative_to(self.base)) if p.is_relative_to(self.base) else str(p)
    def warn(self,msg):
        msg=str(msg)
        if len(self.warnings)<60 and msg not in self.warnings:self.warnings.append(msg)
    def node(self,site,v,kind=None,parents=(),label='',formula='',text=None,scope='',note=''):
        m=self.sites[site]
        kind=kind or m['kind']
        text=show(v) if text is None else text
        self.sequence+=1
        ix=self.sequence
        links=[(a,b.id if isinstance(b,Signal) else b) for a,b in parents if b]
        if len(links)>self.fanout:
            k=len(links)-self.fanout
            self.omitted+=k
            note=(note+'  ' if note else '')+str(k)+' dependencies omitted by the fanout limit.'
            links=links[:self.fanout//2]+links[-(self.fanout-self.fanout//2):]
        rec=dict(id=ix,site=site,kind=kind,label=label or m.get('name') or m['expr'],value=text,
                 parents=links,scope=scope)
        if formula:rec['formula']=formula
        if note:rec['note']=note
        self.nodes[ix]=rec
        if len(self.nodes)>self.limit*1.15:
            self.trim(ix)
        return Signal(ix,v,text)
    def trim(self,current):
        """Prefer ancestors of values still in scope over unrelated recent events."""
        work=[v for v in [*self.outputs,*self.files,self.fallback] if v]
        for scope in list(self.scopes):
            work.extend([*scope.env.values(),*scope.last.values()])
        protected=set()
        while work and len(protected)<self.limit:
            sig=work.pop()
            if not sig or sig.id in protected:continue
            protected.add(sig.id)
            if sig.fields:work.extend(sig.fields.values())
            if sig.items:work.extend(a for _,a in sig.items)
        keep=set()
        pending=deque([current,*sorted(protected,reverse=True)])
        while pending and len(keep)<self.limit:
            i=pending.popleft()
            if i in keep or i not in self.nodes:continue
            keep.add(i)
            pending.extend(parent for _,parent in self.nodes[i]['parents'])
        self.lost+=len(self.nodes)-len(keep)
        self.nodes={i:self.nodes[i] for i in keep}
    def emit(self,c,text,site=0):
        if not text.strip():return
        if c:
            site=c.s
            args=[('printed '+str(i),a) for i,a in c.args if i not in ('file','flush')]
            args.extend(c.caller.guards(site))
            if not args and c.ret:args=[('result',c.ret)]
            scope=c.caller.name
        else:args=[];scope=''
        v=self.node(site,text,'output',args,'Standard output',text=short(text.rstrip('\r\n'),2000),scope=scope,
                    note='' if c else 'Output from code without an instrumented Python call site.')
        self.outputs.append(v)
    def object_fields(self,obj,create=False):
        ix=id(obj)
        if ix in self.attributes:
            ref,fields=self.attributes[ix]
            if ref() is obj:return fields
        if create:
            try:ref=weakref.ref(obj,lambda r:self.attributes.pop(ix,None))
            except TypeError:return None
            fields={}
            self.attributes[ix]=(ref,fields)
            return fields
        return None

class Stream:
    def __init__(self,trace,stream):
        self.trace=trace
        self.stream=stream
    def __getattr__(self,k):return getattr(self.stream,k)
    def write(self,s):
        n=self.stream.write(s)
        if not s:return n
        f=sys._getframe(1)
        c=self.trace.pending.get(id(f))
        if c is not None:
            if len(c.lines)<2048:c.lines.append(s[:3000])
        elif s.strip():
            self.trace.emit(None,s)
        return n
    def writelines(self,lines):
        for line in lines:self.write(line)
    def __enter__(self):return self
    def __exit__(self,*exc):return self.stream.__exit__(*exc)

class Scope:
    def __init__(self,run,module,name='<module>',outer=None,call=None):
        self.run=run
        self.run.scopes.add(self)
        self.meta=run.sites
        self.module=module
        self.outer=outer
        self.name=name
        self.call=call
        self.env={}
        self.last={}
        self.redirects={}
        self.loops={}
        self.collections={}
        self.defaults={}
        self.before={}
        if outer is None:
            self.top=self
            run.modules[module]=self
        else:self.top=outer.top
    def ref(self,i):
        return self.last.get(i)
    def deps(self,s):
        return [(k,self.last[j]) for k,j in self.meta[s]['inputs'] if j in self.last]
    def guards(self,s):
        return [('when '+str(active),self.last[j]) for j,active in self.meta[s]['guards'] if j in self.last]
    def event(self,s,v,kind=None,parents=None,**kw):
        sig=self.run.node(s,v,kind,self.deps(s) if parents is None else parents,scope=self.name,**kw)
        self.last[s]=sig
        return sig
    def clear(self,s):
        for _,idx in self.meta[s]['inputs']:self.last.pop(idx,None)
    def lookup(self,name):
        f=self
        while f:
            if name in f.redirects:return f.redirects[name].env.get(name)
            if name in f.env:return f.env[name]
            f=f.outer
        return None
    def redirect(self,s):
        m=self.meta[s]
        for name in m['names']:
            f=self.top
            if m['kind']=='nonlocal':
                f=self.outer
                while f.outer and name not in f.env:f=f.outer
            self.redirects[name]=f
    def bind(self,name,sig):
        self.redirects.get(name,self).env[name]=sig
    def val(self,s,v):
        m=self.meta[s]
        k=m['kind']
        if k=='literal' and s in self.last:return v
        if k=='read':
            name=m['name']
            if m['comp']:
                it=self.meta[m['comp']]
                if it['kind']=='function':
                    c=self.run.pending.get(id(sys._getframe(1).f_back))
                    matching=[('input',a) for _,a in c.args if a and a.ident==id(v)] if c else []
                    self.event(s,v,'parameter',matching,label=name)
                else:
                    origin=self.deps(m['comp'])
                    self.event(s,v,'iteration',origin,label=name)
                return v
            src=self.lookup(name)
            if src and src.ident==id(v):
                # Retain the current contents of a mutated list or dictionary when it
                # is printed as a whole. Simple indexing still selects exactly one field.
                if type(v) in (list,dict) and src.fields is not None and src.text!=show(v):
                    deps=[(str(k),q) for k,q in src.fields.items()]
                    self.event(s,v,'mutation',deps or [('initial',src)],label=name).alias(src)
                    return v
                self.last[s]=src
                return v
            if src and src.raw is not MISSING and type(src.raw) is type(v) and src.raw==v:
                self.last[s]=src
                return v
            fields=self.run.object_fields(v)
            if s in self.last and self.last[s].ident==id(v) and not fields:return v
            sig=self.event(s,v,'external',[],label=name,note='Read from the active Python namespace.')
            if fields is not None:sig.fields=fields
            return v
        parents=self.deps(s)
        if k=='attribute':
            base=self.ref(m['inputs'][0][1]) if m['inputs'] else None
            name=m['name']
            origin=None
            if base:
                if base.module in self.run.modules:
                    origin=self.run.modules[base.module].env.get(name)
                if base.fields is not None:origin=base.fields.get(name) or origin
                if not origin and base.ident in self.run.attributes:
                    origin=self.run.attributes[base.ident][1].get(name)
            if origin and origin.ident==id(v):
                self.event(s,v,'attribute',[('defined by',origin)],label=m['expr']).alias(origin)
            else:
                sig=self.event(s,v,'attribute',parents,label=m['expr'])
                fields=self.run.object_fields(v)
                if fields is not None:sig.fields=fields
            return v
        if k=='lookup':
            q=self.ref(m['base']); index=self.ref(m['key'])
            orig=None
            if q and index and index.raw is not MISSING and q.fields is not None:
                keyval=index.raw
                if type(keyval) is int and keyval<0 and keyval not in q.fields:
                    keyval+=len(q.fields)
                orig=q.fields.get(keyval)
            if orig and orig.ident==id(v):
                parents=[('selected value',orig),('index',index)]
            else:orig=None
            sig=self.event(s,v,parents=parents)
            if orig:sig.alias(orig)
            else:
                fs=self.run.object_fields(v)
                if fs is not None:sig.fields=fs
            return v
        f=''
        if k=='calculation' and len(parents)==2:
            f=parents[0][1].text+' '+OPS.get(m['op'],m['op'])+' '+parents[1][1].text
        elif k=='unary' and parents:f=OPS.get(m['op'],'')+parents[0][1].text
        elif k=='await' and parents and parents[0][1].items:
            parents=[('returned',parents[0][1].items[-1][1])]
        sig=self.event(s,v,parents=parents,formula=short(f))
        if k=='collection' and type(v) in (list,tuple) and not m['starred']:
            sig.fields={int(a):p for a,p in parents}
        elif k=='dictionary':
            sig.fields={}
            for a,b in m['fields']:
                idx=self.ref(a);src=self.ref(b)
                if idx and src and idx.raw is not MISSING:sig.fields[idx.raw]=src
                if not a and src and src.fields:sig.fields.update(src.fields)
        elif k=='binding':
            if parents:sig.alias(parents[0][1])
            self.bind(m['name'],sig)
        elif k=='choice' and parents:sig.alias(parents[-1][1])
        elif k=='await' and parents:sig.alias(parents[0][1])
        return v

    def before_update(self,s,v):
        m=self.meta[s]
        target=m['targets'][0]
        prev=None
        if target[0]=='name':prev=self.lookup(target[1])
        elif target[0] in ('item','attr'):
            obj=self.ref(target[1])
            k=target[2] if target[0]=='attr' else (self.ref(target[2]).raw if self.ref(target[2]) else MISSING)
            if obj and obj.fields is not None:prev=obj.fields.get(k)
        self.before[s]=prev
        return v
    def _save(self,s,target,source,loc,kind,guards=(),position=None):
        tag=target[0]
        if tag=='unpack':
            for i,part in enumerate(target[1]):
                child=source.fields.get(i) if source and source.fields else None
                self._save(s,part,child or source,loc,kind,guards,i)
            return
        if tag=='star':
            self._save(s,target[1],source,loc,kind,guards)
            return
        formula=''
        deps=[('value' if position is None else 'item '+str(position),source)]
        meta=self.meta[s]
        if kind=='update':
            prior=self.before.get(s)
            deps=[('previous',prior),('change',source)]
            if prior and source:
                formula=prior.text+' '+OPS.get(meta['op'],'?')+' '+source.text
        if tag=='name':
            name=target[1]
            if name not in loc:return
            v=loc[name]
            sig=self.event(s,v,kind,deps+list(guards),label=name,formula=short(formula))
            if source and id(v)==source.ident:sig.alias(source)
            elif kind=='update' and self.before.get(s):sig.alias(self.before[s])
            else:
                fs=self.run.object_fields(v)
                if fs is not None:sig.fields=fs
            self.bind(name,sig)
            if self.module=='__main__' and self.outer is None and kind not in ('iteration','context'):
                self.run.fallback=sig
        elif tag in ('item','attr'):
            base=self.ref(target[1])
            if not base:return
            k=target[2] if tag=='attr' else self.ref(target[2])
            if tag=='item':k=k.raw if k else MISSING
            if k is MISSING:return
            if base.fields is None:base.fields={}
            if source and kind!='update':
                base.fields[k]=source
            else:
                base.fields[k]=self.event(s,MISSING,kind,deps+list(guards),formula=short(formula),
                                          note='In-place result is read at the next access.')
    def store(self,s):
        m=self.meta[s]
        f=sys._getframe(1)
        if not m['inputs']:return
        source=self.ref(m['inputs'][0][1])
        env=f.f_locals
        if any(t[0]=='name' and t[1] in self.redirects for t in m['targets']):
            env={**f.f_globals,**env}
        for t in m['targets']:
            self._save(s,t,source,env,m['kind'],self.guards(s))
    def expression(self,s):
        if self.module=='__main__' and s in self.last and self.last[s].raw is not None:
            self.run.fallback=self.last[s]
    def begin_loop(self,s,v):
        self.loops[s]=0
        return v
    def iteration(self,s):
        it=self.loops.get(s,0)
        self.loops[s]=it+1
        deps=self.deps(s)
        if not deps:return
        src=deps[0][1]
        if src.fields and it in src.fields:src=src.fields[it]
        elif src.items and len(src.items)>it:src=src.items[it][1]
        self._save(s,self.meta[s]['targets'][0],src,sys._getframe(1).f_locals,'iteration',position=it)
    def imported(self,s):
        f=sys._getframe(1)
        env=f.f_locals
        for local,mod,symbol in self.meta[s]['names']:
            if mod.startswith('.'):
                pkg=f.f_globals.get('__package__')
                if pkg:
                    try:mod=importlib.util.resolve_name(mod,pkg)
                    except (ValueError,ImportError):pass
            self.run.imports.setdefault(mod,set()).add(self.module)
            names=[local]
            if local=='*':
                imported=sys.modules.get(mod)
                if not imported:continue
                names=[n for n in vars(imported) if n in env and not n.startswith('_')]
            for n in names:
                if n not in env:continue
                v=env[n]
                if type(v) is types.ModuleType:
                    self.run.imports.setdefault(v.__name__,set()).add(self.module)
                owner=self.run.modules.get(mod)
                prev=owner.env.get(n if symbol=='*' else symbol) if owner else None
                sig=self.event(s,v,'import',[('definition',prev)],label=n,note='Imported from '+mod)
                if prev:sig.alias(prev)
                self.bind(n,sig)
    def defined(self,s):
        m=self.meta[s];name=m['name']
        loc=sys._getframe(1).f_locals
        if name not in loc:return
        obj=loc[name]
        self.defaults[s]={k:self.ref(i) for k,i in m.get('defaults',{}).items()}
        sig=self.event(s,obj,m['kind'],[],label=name)
        self.bind(name,sig)
    def child(self,s):
        frame=sys._getframe(1)
        m=self.meta[s]
        c=self.run.deferred.pop(id(frame),None)
        if c is None and frame.f_back:
            c=self.run.pending.get(id(frame.f_back))
            if c and c.code is not None and c.code is not frame.f_code:
                c=None
        if c:c.callee=True
        sub=Scope(self.run,self.module,m['name'],self,c)
        loc=frame.f_locals
        argv=m['params']
        offset=1 if c and (c.bound or c.type is type and m['name'] in ('__init__','__new__')) else 0
        args=dict(c.args) if c else {}
        defaults=self.defaults.get(s,{})
        for j,name in enumerate([*argv,*m['keys'],m['vararg'],m['kwarg']]):
            if not name or name not in loc:continue
            v=loc[name]
            src=args.get(name)
            if j<len(argv):
                if j>=offset:src=args.get(j-offset,src)
                elif c:src=c.receiver
            src=src or defaults.get(name)
            if src and src.ident!=id(v):src=None
            links=[('argument',src)] if src else []
            if not src and c:
                links=[('expanded input',q) for i,q in c.args if i in ('*','**')]
            if name==m['vararg'] or name==m['kwarg']:
                links=[(str(i),q) for i,q in args.items() if (name==m['vararg'] and type(i) is int and i+offset>=len(argv))
                       or (name==m['kwarg'] and type(i) is str and i not in argv+m['keys'])]
            val=sub.event(s,v,'parameter',links,label=name)
            if src:val.alias(src)
            elif name==m['kwarg']:val.fields=dict(links)
            elif name==m['vararg']:val.fields={i:p for i,(_,p) in enumerate(links)}
            elif j==0 and (name in ('self','cls') or offset):
                val.fields=self.run.object_fields(v,True)
            else:
                val.fields=self.run.object_fields(v)
            sub.env[name]=val
        return sub
    def pre(self,s,func):
        frameid=id(sys._getframe(1))
        prev=self.run.pending.get(frameid)
        if prev and prev.s==s:prev=prev.previous
        c=Call(s,self,prev,func)
        fs=self.meta[s]['func']
        if fs and self.meta[fs]['kind']=='attribute' and self.meta[fs]['inputs']:
            c.receiver=self.ref(self.meta[fs]['inputs'][0][1])
        self.run.pending[frameid]=c
        return func
    def arg(self,s,index,name,v):
        c=self.run.pending.get(id(sys._getframe(1)))
        while c and c.s!=s:c=c.previous
        if c:
            src=self.ref(index) or self.event(s,v,'argument',[],label=str(name))
            c.args.append((name,src))
        return v
    def returned(self,s,v):
        src=self.deps(s)
        sig=self.event(s,v,'return',src+self.guards(s),label='return '+self.name)
        if src:sig.alias(src[0][1])
        if self.call:
            self.call.ret=sig
            self.call.yields.append(('return',sig))
        return v
    def yielded(self,s,v):
        if self.call and len(self.call.yields)<self.run.fanout:
            self.call.yields.append(('yield',self.event(s,v,'yield',self.deps(s)+self.guards(s))))
        return v
    def lambda_value(self,s,index,v):
        c=self.run.pending.get(id(sys._getframe(1).f_back))
        if c:
            result=self.ref(index)
            if c.code is sys._getframe(1).f_code:c.ret=result
            elif result and len(c.results)<self.run.fanout:c.results.append(('lambda',result))
        return v
    def source(self,s,v):
        m=self.meta[s]
        if m['first']:
            self.collections[m['owner']]=[]
            self.run.clipped_items.discard(m['owner'])
        return v
    def item(self,s,ix,keyidx,v):
        result=self.ref(ix); k=self.ref(keyidx)
        slots=self.collections.get(s)
        if slots is not None and result:
            if len(slots)<self.run.fanout:
                slots.append((k.raw if k and k.raw is not MISSING else len(slots),result))
            elif keyidx and k and k.raw is not MISSING and len(slots)<self.run.limit:
                # Key lookups into large manifests need the selected record even
                # when the whole dictionary would exceed a display limit.
                slots.append((k.raw,result))
            else:
                self.run.omitted+=1
                self.run.clipped_items.add(s)
                sig=self.ref(s)
                if sig and sig.id in self.run.nodes:
                    self.run.nodes[sig.id]['note']='Only the first items were retained. Raise --fanout.'
        return v
    def collected(self,s,v):
        coll=self.collections.get(s,[])
        deps=[(str(k),e) for k,e in coll]
        if not deps:deps=[a for it in self.meta[s]['iters'] for a in self.deps(it)]
        sig=self.event(s,v,parents=deps)
        if s in self.run.clipped_items:self.run.nodes[sig.id]['note']='Only the first items were retained. Raise --fanout.'
        if self.meta[s]['kind']=='generator':sig.items=coll
        else:sig.fields=dict(coll)
        return v

    def post(self,s,v):
        fid=id(sys._getframe(1))
        c=self.run.pending.pop(fid,None)
        while c and c.s!=s:c=c.previous
        if not c:
            self.event(s,v,'boundary',[],note='Call context unavailable.')
            return v
        if c.previous:self.run.pending[fid]=c.previous
        m=self.meta[s];name=m['name']
        if c.lines:
            self.run.emit(c,''.join(c.lines))
        args=[(str(k),sig) for k,sig in c.args]
        expanded=[]
        for role,src in args:
            members=src.items
            if not members and src.fields and c.name in ('sum','prod','min','max','mean','fsum','join','all','any'):
                members=list(src.fields.items())
            if members:
                expanded.extend((str(a),b) for a,b in members)
            else:expanded.append((role,src))
        if c.receiver and not c.receiver.module:
            expanded.insert(0,('receiver',c.receiver))
        if c.results:expanded.extend(c.results)
        truncated=any('Raise --fanout' in self.run.nodes.get(source.id,{}).get('note','') for _,source in args)
        if c.module:self.run.library_calls[c.module]=self.run.library_calls.get(c.module,0)+1
        label=name+'()'
        formula=''
        if c.ret and c.ret.ident==id(v):
            sig=self.event(s,v,'call',[('returned',c.ret)],label=label).alias(c.ret)
        else:
            boundary=c.module or (c.file and self.run.filename(c.file))
            desc='Call boundary'
            if boundary:desc+=' in '+boundary
            if c.file:desc+=' at '+str(c.file)
            if not truncated and c.name in ('sum','prod','fsum') and len(expanded)>1 and all(k.isnumeric() for k,_ in expanded):
                formula=short((' * ' if c.name=='prod' else ' + ').join(p.text for _,p in expanded),450)
            kind='library' if not c.callee else 'call'
            if c.name in ('input','read_text','read_bytes','read','readline','readlines','getenv','open','load','loads','loadtxt','read_csv'):
                kind='input'
            if c.name in ('dict','list','set','tuple'):kind='collection'
            sig=self.event(s,v,kind,expanded,label=label,formula=formula,note=desc if not c.callee else '')
            fields=self.run.object_fields(v)
            if fields is not None:sig.fields=fields
            if type(v) is dict and c.name=='dict':
                sig.fields={}
                for i,src in c.args:
                    if type(i) is int or i=='**':
                        if src.fields:sig.fields.update(src.fields)
                    else:sig.fields[i]=src
            elif type(v) in (list,tuple) and c.name in ('list','tuple') and c.args:
                a=c.args[0][1]
                sig.fields={i:x for i,(_,x) in enumerate(a.items)} if a.items else a.fields
            if type(v) in (types.GeneratorType,types.CoroutineType,types.AsyncGeneratorType):
                fr=v.gi_frame if type(v) is types.GeneratorType else v.cr_frame if type(v) is types.CoroutineType else v.ag_frame
                if fr is not None and len(self.run.deferred)<10000:
                    self.run.deferred[id(fr)]=c
                sig.items=c.yields
        if truncated:self.run.nodes[sig.id]['note']='Only the first items were retained. Raise --fanout.'
        if c.receiver and c.name in ('append','extend','update','setdefault','clear') and c.receiver.fields is not None:
            fs=c.receiver.fields
            if c.name=='append' and args:fs[len(fs)]=args[0][1]
            elif c.name=='clear':fs.clear()
            elif c.name=='extend' and args and args[0][1].fields:
                for q in list(args[0][1].fields.values()):fs[len(fs)]=q
            elif c.name=='update':
                for j,q in c.args:
                    if type(j) is str and j!='**':fs[j]=q
                    elif q.fields:fs.update(q.fields)
            elif c.name=='setdefault' and len(args)==2:
                fs.setdefault(args[0][1].raw,args[1][1])
        if not c.lines and c.name in ('write','write_text','write_bytes','writelines','writerow','writerows','dump','print') and args:
            result=args[0][1]
            if result.text.strip():
                self.run.files.append(self.event(s,MISSING,'file',expanded,label=name,text=result.text))
        return v

