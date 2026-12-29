"""A source transformer. Calls, arithmetic, and stores still run in the target frame."""
import ast
import io
import tokenize
import sys

# All metadata uses the original ranges, including unicode columns and multiline expressions.
class Rewriter(ast.NodeTransformer):
    def __init__(self, run, path, text, token):
        self.run = run
        self.path = path
        self.text = text.splitlines(keepends=True)
        self.raw = [s.encode("utf8") for s in self.text]
        self.scope = token
        self.comp = []
        self.srefs = {}
        self.class_depth = 0
        self.guard = []
        self.return_type = "module"

    def code(self, node):
        if not getattr(node, 'lineno', None):
            return ""
        a, b = node.lineno - 1, (node.end_lineno or node.lineno) - 1
        if b == a:
            v = self.raw[a][node.col_offset:node.end_col_offset]
        elif b - a > 7:
            v = self.raw[a][node.col_offset:] + b" ... " + self.raw[b][:node.end_col_offset]
        else:
            v = self.raw[a][node.col_offset:] + b"".join(self.raw[a+1:b]) + self.raw[b][:node.end_col_offset]
        return v[:500].decode("utf8", "replace").strip()

    def site(self, node, kind, inputs=(), **meta):
        ix = len(self.run.sites)
        self.run.sites.append(dict(file=self.path, line=getattr(node, 'lineno', 1),
                                   col=getattr(node, 'col_offset', 0) + 1,
                                   expr=self.code(node), kind=kind,
                                   inputs=[(label, n) for label, n in inputs if n],
                                   guards=tuple(self.guard), **meta))
        return ix

    @staticmethod
    def ref(n):
        return getattr(n, '_vt_id', 0)

    def hook(self, name, loc, idx, *args, ref=False):
        owner = ast.Name(id=self.scope, ctx=ast.Load())
        result = ast.Call(func=ast.Attribute(value=owner, attr=name, ctx=ast.Load()),
                          args=[ast.Constant(idx), *args], keywords=[])
        if ref:
            result._vt_id = idx
        return ast.copy_location(result, loc)

    def wrap(self, n, kind, inputs=(), **meta):
        sid = self.site(n, kind, inputs, **meta)
        return self.hook('val', n, sid, n, ref=True)

    def stmt(self, method, loc, sid, *args):
        return ast.copy_location(ast.Expr(value=self.hook(method, loc, sid, *args)), loc)

    def block(self, body, doc=False):
        out = []
        for i, node in enumerate(body):
            if doc and i == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                out.append(node)
                continue
            v = self.visit(node)
            if v is not None:
                out.extend(v if isinstance(v, list) else [v])
        return out

    def visit_Module(self, n):
        n.body = self.block(n.body, doc=True)
        return n

    def visit_Name(self, n):
        if isinstance(n.ctx, ast.Load):
            scope = next((s for s, names in reversed(self.comp) if n.id in names), 0)
            return self.wrap(n, 'read', name=n.id, comp=scope)
        return n

    def visit_Constant(self, n):
        return self.wrap(n, 'literal')

    def visit_BinOp(self, n):
        n.left, n.right = self.visit(n.left), self.visit(n.right)
        return self.wrap(n, 'calculation', [('left', self.ref(n.left)),('right', self.ref(n.right))],
                         op=type(n.op).__name__)

    def visit_UnaryOp(self, n):
        n.operand = self.visit(n.operand)
        return self.wrap(n, 'unary', [('operand', self.ref(n.operand))], op=type(n.op).__name__)

    def _choice(self, n, fields, label):
        # Discard previous iterations' results before short-circuiting.
        s = self.site(n, label, [(role, self.ref(item)) for role,item in fields])
        before = self.hook('clear', n, s)
        pair = ast.Tuple(elts=[before,n], ctx=ast.Load())
        expr = ast.Subscript(value=pair, slice=ast.Constant(1), ctx=ast.Load())
        return self.hook('val', n, s, expr, ref=True)

    def visit_Compare(self, n):
        n.left=self.visit(n.left)
        n.comparators=[self.visit(a) for a in n.comparators]
        return self._choice(n, [('left',n.left)]+[(type(op).__name__,a) for op,a in zip(n.ops,n.comparators)], 'comparison')

    def visit_BoolOp(self, n):
        n.values=[self.visit(a) for a in n.values]
        return self._choice(n, [('term',a) for a in n.values], 'logic')

    def visit_IfExp(self,n):
        n.test, n.body, n.orelse = map(self.visit, (n.test,n.body,n.orelse))
        return self._choice(n, [('condition',n.test),('true',n.body),('false',n.orelse)], 'choice')

    def visit_Attribute(self,n):
        n.value = self.visit(n.value)
        if isinstance(n.ctx, ast.Load):
            return self.wrap(n,'attribute',[('object',self.ref(n.value))],name=n.attr)
        return n

    def visit_Subscript(self,n):
        n.value, n.slice = self.visit(n.value), self.visit(n.slice)
        if not isinstance(n.ctx, ast.Load):
            return n
        items=[('container', self.ref(n.value))]
        if isinstance(n.slice,ast.Slice):
            items.extend((k,self.ref(getattr(n.slice,k))) for k in ('lower','upper','step'))
        else:
            items.append(('index',self.ref(n.slice)))
        return self.wrap(n,'lookup',items,base=self.ref(n.value),key=self.ref(n.slice))

    def visit_Slice(self,n):
        for field in ('lower','upper','step'):
            arg=getattr(n,field)
            if arg is not None:setattr(n,field,self.visit(arg))
        return n

    def sequence(self,n):
        n.elts=[self.visit(a) for a in n.elts]
        if not isinstance(getattr(n,'ctx',ast.Load()),ast.Load):return n
        if any(isinstance(a,ast.Slice) for a in n.elts):return n
        return self.wrap(n,'collection',[(str(i),self.ref(a.value if isinstance(a,ast.Starred) else a)) for i,a in enumerate(n.elts)],
                         starred=any(isinstance(a,ast.Starred) for a in n.elts))
    visit_Tuple=visit_Set=visit_List=sequence

    def visit_Dict(self,n):
        n.keys=[self.visit(k) if k is not None else k for k in n.keys]
        n.values=[self.visit(v) for v in n.values]
        fields=[(self.ref(k),self.ref(v)) for k,v in zip(n.keys,n.values)]
        return self.wrap(n,'dictionary',[(role,j) for key,val in fields for role,j in [('key',key),('value',val)]],fields=fields)

    def visit_JoinedStr(self,n):
        items=[]
        def formatted(values):
            for v in values:
                if isinstance(v, ast.FormattedValue):
                    v.value=self.visit(v.value)
                    items.append(('formatted',self.ref(v.value)))
                    if v.format_spec:formatted(v.format_spec.values)
        formatted(n.values)
        return self.wrap(n,'format',items)

    def visit_Call(self,n):
        n.func=self.visit(n.func)
        s=self.site(n,'call',func=self.ref(n.func),name=self.code(n.func))
        n.func=self.hook('pre',n.func,s,n.func)
        def arg(v,name):
            x=self.visit(v)
            return self.hook('arg',v,s,ast.Constant(self.ref(x)),ast.Constant(name),x)
        for i, v in enumerate(n.args):
            if isinstance(v,ast.Starred):
                v.value=arg(v.value,'*')
            else:n.args[i]=arg(v,i)
        for k in n.keywords:k.value=arg(k.value,k.arg or '**')
        return self.hook('post',n,s,n,ref=True)

    def _target(self,t):
        if isinstance(t,ast.Name):return ('name',t.id)
        if isinstance(t,ast.Starred):return ('star',self._target(t.value))
        if isinstance(t,(ast.List,ast.Tuple)):return ('unpack',[self._target(a) for a in t.elts])
        if isinstance(t,ast.Attribute):return ('attr',self.ref(t.value),t.attr)
        if isinstance(t,ast.Subscript):return ('item',self.ref(t.value),self.ref(t.slice))
        return ('unknown',)

    def _store(self,n,targets,kind='assignment'):
        n.value=self.visit(n.value)
        for target in targets:self.visit(target)
        i=self.site(n,kind,[('value',self.ref(n.value))],targets=[self._target(t) for t in targets],
                    name=' = '.join(self.code(t) for t in targets),op=type(n.op).__name__ if hasattr(n,'op') else '')
        if kind=='update':
            n.value=self.hook('before_update',n,i,n.value)
        return [n,self.stmt('store',n,i)]

    def visit_Assign(self,n):return self._store(n,n.targets)
    def visit_AnnAssign(self,n):return self._store(n,[n.target]) if n.value is not None else n
    def visit_AugAssign(self,n):return self._store(n,[n.target],'update')

    def visit_NamedExpr(self,n):
        n.value=self.visit(n.value)
        return self.wrap(n,'binding',[('value',self.ref(n.value))],name=n.target.id)

    def visit_Expr(self,n):
        n.value=self.visit(n.value)
        if self.return_type=='module' and self.ref(n.value):
            return [n,self.stmt('expression',n,self.ref(n.value))]
        return n

    def visit_If(self,n):
        n.test=self.visit(n.test)
        for field,active in [('body',True),('orelse',False)]:
            self.guard.append((self.ref(n.test),active))
            setattr(n,field,self.block(getattr(n,field)))
            self.guard.pop()
        return n

    def visit_While(self,n):
        n.test=self.visit(n.test)
        self.guard.append((self.ref(n.test),True))
        n.body=self.block(n.body)
        self.guard.pop()
        n.orelse=self.block(n.orelse)
        return n

    def visit_For(self,n):
        n.iter=self.visit(n.iter)
        self.visit(n.target)
        sid=self.site(n.target,'iteration',[('iterable',self.ref(n.iter))],targets=[self._target(n.target)],name=self.code(n.target))
        n.iter=self.hook('begin_loop',n,sid,n.iter)
        n.body=[self.stmt('iteration',n,sid)]+self.block(n.body)
        n.orelse=self.block(n.orelse)
        return n
    visit_AsyncFor=visit_For

    def visit_With(self,n):
        starts=[]
        for item in n.items:
            item.context_expr=self.visit(item.context_expr)
            if item.optional_vars:
                self.visit(item.optional_vars)
                sid=self.site(item.context_expr,'context',[('manager',self.ref(item.context_expr))],targets=[self._target(item.optional_vars)],name=self.code(item.optional_vars))
                starts.append(self.stmt('store',item.context_expr,sid))
        # Avoid transforming the new observer statements.
        
        n.body=starts+self.block(n.body)
        return n
    visit_AsyncWith=visit_With

    def visit_Import(self,n):
        names=[(a.asname or a.name.split('.')[0],a.name,None) for a in n.names]
        sid=self.site(n,'import',names=names)
        return [n,self.stmt('imported',n,sid)]

    def visit_ImportFrom(self,n):
        if n.module=='__future__':return n
        names=[(a.asname or a.name,'.'*n.level+(n.module or ''),a.name) for a in n.names]
        sid=self.site(n,'import',names=names)
        return [n,self.stmt('imported',n,sid)]

    def visit_Global(self,n):
        return [n,self.stmt('redirect',n,self.site(n,'global',names=n.names))]
    def visit_Nonlocal(self,n):
        return [n,self.stmt('redirect',n,self.site(n,'nonlocal',names=n.names))]

    def visit_Return(self,n):
        if n.value is not None:
            n.value=self.visit(n.value)
            s=self.site(n,'return',[('value',self.ref(n.value))])
            n.value=self.hook('returned',n,s,n.value)
        return n

    def visit_Yield(self,n):
        if n.value is not None:
            n.value=self.visit(n.value)
            s=self.site(n,'yield',[('value',self.ref(n.value))])
            n.value=self.hook('yielded',n,s,n.value)
        return n

    def visit_Await(self,n):
        n.value=self.visit(n.value)
        return self.wrap(n,'await',[('coroutine',self.ref(n.value))])

    def visit_Match(self,n):
        n.subject=self.visit(n.subject)
        for case in n.cases:
            if case.guard:case.guard=self.visit(case.guard)
            case.body=self.block(case.body)
        return n

    def visit_TypeAlias(self,n):
        return n

    def _function(self,n):
        islambda=isinstance(n,ast.Lambda)
        if not islambda:
            n.decorator_list=[self.visit(d) for d in n.decorator_list]
        a=n.args
        argv=[k.arg for k in a.posonlyargs+a.args]
        keys=[k.arg for k in a.kwonlyargs]
        a.defaults=[self.visit(v) for v in a.defaults]
        a.kw_defaults=[self.visit(v) if v is not None else v for v in a.kw_defaults]
        defaults={name:self.ref(v) for name,v in zip(argv[len(argv)-len(a.defaults):],a.defaults)}
        defaults.update((k,self.ref(v)) for k,v in zip(keys,a.kw_defaults) if v is not None)
        name=getattr(n,'name','<lambda>')
        s=self.site(n,'function',name=name,params=argv,keys=keys,defaults=defaults,
                    vararg=a.vararg.arg if a.vararg else None,kwarg=a.kwarg.arg if a.kwarg else None)
        if islambda:
            self.comp.append((s,set(argv+keys)))
            n.body=self.visit(n.body)
            self.comp.pop()
            n.body=self.hook('lambda_value',n,s,ast.Constant(self.ref(n.body)),n.body)
            return self.wrap(n,'lambda')
        previous=(self.scope,self.comp,self.guard,self.class_depth,self.return_type)
        init=self.hook('child',n,s)
        self.scope=self.scope.split('_fn_')[0]+'_fn_'+str(s)
        self.comp,self.guard,self.class_depth=[],[],0
        self.return_type='function'
        assign=ast.copy_location(ast.Assign(targets=[ast.Name(id=self.scope,ctx=ast.Store())],value=init),n)
        body=self.block(n.body,doc=True)
        start=int(bool(ast.get_docstring(n,clean=False) is not None))
        body.insert(start,assign)
        n.body=body
        self.scope,self.comp,self.guard,self.class_depth,self.return_type=previous
        return [n,self.stmt('defined',n,s)]

    visit_FunctionDef=visit_AsyncFunctionDef=visit_Lambda=_function

    def visit_ClassDef(self,n):
        n.decorator_list=[self.visit(d) for d in n.decorator_list]
        n.bases=[self.visit(x) for x in n.bases]
        self.class_depth+=1
        old=self.return_type
        self.return_type='class'
        n.body=self.block(n.body,doc=True)
        self.return_type=old
        self.class_depth-=1
        sid=self.site(n,'class',name=n.name)
        return [n,self.stmt('defined',n,sid)]

    def _comprehension(self,n):
        sid=self.site(n,'generator' if isinstance(n,ast.GeneratorExp) else 'comprehension')
        before=len(self.comp)
        iters=[]
        for index,gen in enumerate(n.generators):
            gen.iter=self.visit(gen.iter)
            self.visit(gen.target)
            names=[z.id for z in ast.walk(gen.target) if isinstance(z,ast.Name) and isinstance(z.ctx,ast.Store)]
            it=self.site(gen.target,'iterator',[('source',self.ref(gen.iter))],owner=sid,names=names,first=index==0)
            iters.append(it)
            gen.iter=self.hook('source',gen.iter,it,gen.iter)
            self.comp.append((it,set(names)))
            gen.ifs=[self.visit(k) for k in gen.ifs]
        if isinstance(n,ast.DictComp):
            n.key,n.value=self.visit(n.key),self.visit(n.value)
            n.value=self.hook('item',n,sid,ast.Constant(self.ref(n.value)),ast.Constant(self.ref(n.key)),n.value)
        else:
            n.elt=self.visit(n.elt)
            n.elt=self.hook('item',n,sid,ast.Constant(self.ref(n.elt)),ast.Constant(0),n.elt)
        self.comp=self.comp[:before]
        self.run.sites[sid]['iters']=iters
        return self.hook('collected',n,sid,n,ref=True)

    visit_GeneratorExp=visit_ListComp=visit_DictComp=visit_SetComp=_comprehension

    def visit_Assert(self,n):
        n.test=self.visit(n.test)
        if n.msg is not None:n.msg=self.visit(n.msg)
        return n

def compile_file(run,path,token):
    with tokenize.open(path) as f:text=f.read()
    tree=ast.parse(text,filename=str(path))
    while token in text:token+='x'
    loc=run.filename(path)
    tree=Rewriter(run,loc,text,token).visit(tree)
    ast.fix_missing_locations(tree)
    code=compile(tree, str(path), 'exec',dont_inherit=True)
    return code,token

