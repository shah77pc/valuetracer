"""Collapse an observed numeric output to a single equation, without evaluating source."""
import math
import operator
import re

# Parentheses preserve the operation order even when floats are not associative.
OPS={
    '+':(operator.add,10), '-':(operator.sub,10), '*':(operator.mul,20),
    '/':(operator.truediv,20), '//':(operator.floordiv,20), '%':(operator.mod,20),
    '**':(operator.pow,30), '<<':(operator.lshift,7), '>>':(operator.rshift,7),
    '&':(operator.and_,6), '^':(operator.xor,5), '|':(operator.or_,4)
}
MATH={n:getattr(math,n) for n in ('log','log2','log10','sqrt','exp','sin','cos','tan','ceil','floor','fabs','hypot','atan2','pow','trunc')}
MATH.update(abs=abs,round=round,min=min,max=max,pow=pow)
NUMBER=re.compile(r'^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$')

def numeric(s):
    if not isinstance(s,str) or len(s)>210 or not NUMBER.fullmatch(s):return None
    try:
        n=int(s) if re.fullmatch(r'[+-]?\d+',s) else float(s)
        return n if math.isfinite(n) else None
    except (ValueError,OverflowError):return None

def operand(t,prec,right=False,power=False):
    text,p,x=t
    bracket=p<prec or (right and p==prec) or (power and (p==prec or x<0))
    return '('+text+')' if bracket else text

def binary(op,a,b):
    fn,prec=OPS[op]
    if (op=='**' and abs(b[2])>1000) or (op in ('<<','>>') and abs(b[2])>4096):
        raise ValueError('Large exponent')
    x=fn(a[2],b[2])
    if type(x) is int and x.bit_length()>4096:raise ValueError('Large result')
    if type(x) not in (int,float):raise ValueError('Non-real result')
    return (operand(a,prec,power=op=='**')+' '+op+' '+operand(b,prec,True),prec,x)

def reduce_node(n,args):
    kind=n['kind']
    if kind in ('calculation','update') and len(args)==2:
        op=n.get('operator')
        if not op:
            # Old reports contain a checked, substituted expression.
            q=n.get('formula','').split()
            op=q[1] if len(q)==3 else ''
        if op in OPS:return binary(op,*args)
    if kind=='unary' and len(args)==1 and n['expr'].lstrip().startswith('-'):
        return ('-('+args[0][0]+')',25,-args[0][2])
    if kind=='library' and args:
        name=n.get('function') or n['label'].removesuffix('()').rsplit('.',1)[-1]
        if name in ('float','int') and len(args)==1:
            if name=="float" and type(args[0][2]) is float:return args[0]
            fn=float if name=='float' else int
            return (name+'('+args[0][0]+')',100,fn(args[0][2]))
        if name in ('prod','sum','fsum') and n.get('formula') and '...' not in n['formula']:
            if name=='fsum':
                return ('math.fsum(['+', '.join(a[0] for a in args)+'])',100,math.fsum(a[2] for a in args))
            result=args[0]
            for a in args[1:]:result=binary('*' if name=='prod' else '+',result,a)
            return result
        if name in MATH:
            fn=MATH[name]
            prefix='math.' if fn.__module__=='math' else ''
            return (prefix+name+'('+', '.join(a[0] for a in args)+')',100,fn(*(a[2] for a in args)))
    return None

def one_line(nodes,root,max_chars=24000,*,symbols=None):
    """Only substitute a calculation if its result agrees with the recorded value."""
    nodes={int(i):v for i,v in nodes.items()} if str(root) in nodes else nodes
    todo=[root];seen=set()
    while todo:
        i=todo.pop()
        if i not in seen:
            seen.add(i);todo.extend(x for _,x in nodes[i]['parents'])
    forms={};bounds=set()
    for i in sorted(seen):
        n=nodes[i];v=n['value'];observed=numeric(v)
        kind=n['kind'];form=None
        pairs=[(role,j) for role,j in n['parents'] if role!='index' and role!='condition' and not role.startswith('when ')]
        args=[forms.get(j) for _,j in pairs]
        just=[arg for arg in args if arg is not None]
        if kind in ('output','file','format') and just:
            if len(just)>1:
                forms[i]=(' | '.join(a[0] for a in just),100,None)
                continue
            form=just[0]
            if kind=='format' and form[2] is not None:
                pat=re.search(r':(?:,)?\.(\d+)f\}',n['expr'])
                if pat and int(pat[1])<=50:
                    digits=int(pat[1])
                    form=('round('+form[0]+', '+str(digits)+')',100,round(form[2],digits))
            if observed is not None and form[2]!=observed:form=None
        elif observed is not None:
            if kind in ('read','assignment','binding','parameter','return','call','choice','await','yield','attribute','import','iteration') and len(just)==1 and observed==just[0][2]:
                form=just[0]
            elif kind=='lookup':
                for role,p in n['parents']:
                    if role=='selected value' and forms.get(p) and forms[p][2]==observed:form=forms[p]
            elif len(just)==len(args) and just and all(a[2] is not None for a in just):
                try:
                    tmp=reduce_node(n,args)
                    if tmp and tmp[2]==observed:form=tmp
                except (ArithmeticError,TypeError,ValueError,OverflowError):pass
            if form is None:form=(v,100,observed)
        if symbols and i in symbols and observed is not None:
            form=(symbols[i],100,observed)
        if form and len(form[0])>max_chars:
            form=(v,100,observed)
            bounds.add(i)
        forms[i]=form
    text=' '.join(nodes[root]['value'].splitlines())
    expr=forms.get(root)
    if expr and expr[0]!=text:
        return text+' = '+expr[0]+('  [large intermediates substituted]' if bounds else '')
    return text

