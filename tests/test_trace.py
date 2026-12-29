"""Black-box tests always run the observed program in its own Python process."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT=Path(__file__).resolve().parents[1]

class TraceCase(unittest.TestCase):
    def trace(self,text,files=None,args=(),flags=(),expected=0):
        td=tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        base=Path(td.name)
        for name,source in (files or {}).items():
            p=base/name
            p.parent.mkdir(exist_ok=True,parents=True)
            p.write_text(textwrap.dedent(source),encoding='utf8')
        target=base/'subject.py'
        target.write_text(textwrap.dedent(text),encoding='utf8')
        out=base/'results'
        saved=target.read_bytes()
        opts=dict(cwd=base,capture_output=True,text=True,encoding='utf-8',timeout=100,env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1'))
        py=[sys.executable,'-X','utf8','-B']
        normal=subprocess.run(py+[str(target),*args],**opts)
        traced=subprocess.run(py+[str(ROOT/'trace_value.py'),'--out',str(out),*flags,str(target),*args],**opts)
        self.assertEqual(normal.returncode,expected,normal.stderr)
        self.assertEqual(traced.returncode,expected,traced.stderr[-3000:])
        self.assertEqual(traced.stdout,normal.stdout,traced.stderr[-2000:])
        self.assertEqual(saved,target.read_bytes())
        self.trace_text=(out/'trace.txt').read_text(encoding='utf8')
        self.html=(out/'index.html').read_text(encoding='utf8')
        self.report=json.loads((out/'trace.json').read_bytes())
        self.assertNotIn('%%TRACE_DATA%%',self.html)
        nodes=self.report['nodes']
        self.root=nodes[str(self.report['root'])]
        self.eq=(out/'equation.txt').read_text(encoding="utf8").rstrip('\n')
        self.assertNotIn("\n",self.eq)
        self.assertEqual(self.eq,self.report['equations'][str(self.report['root'])])
        self.slice={}
        stack=[self.root['id']]
        while stack:
            i=stack.pop()
            if i in self.slice:continue
            x=nodes[str(i)]
            self.slice[i]=x
            for _,p in x['parents']:
                self.assertLess(p,i)
                stack.append(p)
        self.values={z['value'] for z in self.slice.values()}
        self.expressions={z['expr'] for z in self.slice.values()}
        self.literals={z['value'] for z in self.slice.values() if z['kind']=='literal'}
        self.modules={m['name']:m for m in self.report['modules']}
        return self.root['value']
    def test_cross_file_format_alias_and_history(self):
        result=self.trace("""
            import rates as r
            print("begin")
            amount = r.price(9, 110)
            ignored=49.5
            print(f"balance {amount:.2f}")
            print()
        """,{'rates.py':"""
            PERCENT=0.05
            def price(x, y):
                p=x*y
                return p*PERCENT
        """})
        self.assertEqual(result,'balance 49.50')
        self.assertEqual(len(self.report['roots']),2)
        self.assertIn('0.05',self.literals)
        self.assertNotIn('49.5',self.literals)
        self.assertEqual(self.modules['rates']['status'],'Python source')
        self.assertIn('p*PERCENT',self.expressions)
    def test_same_numeric_branch(self):
        self.trace("""
            import sys
            x=6
            if sys.argv[1]=="a": y=x*7
            else: y=21+21
            z=42
            print(y)
        """,args=('a',))
        self.assertIn('x*7',self.expressions)
        self.assertNotIn('21+21',self.expressions)
        self.assertNotIn('42',self.literals)
        self.assertIn('sys.argv[1]',self.expressions)
    def test_list_and_closure(self):
        self.trace("""
            def scale(a):
                def op(x, offset=2):
                    return (x+offset) * a
                return op
            f=scale(3)
            values=[f(k) for k in [2,4,7]]
            print(sum(values))
        """)
        self.assertTrue({'2','3','4','7'}<=self.literals, self.literals)
        self.assertIn('(x+offset) * a',self.expressions)
    def test_recursion_updates(self):
        self.trace("""
            def f(n):
                if n==0:return 1
                return n*f(n-1)
            total=0
            for i in [2,3]:
                total+=f(i)
            print(total)
        """)
        self.assertTrue({'1','2','3','0'}<=self.literals,self.literals)
        self.assertEqual(sum(n['kind']=='update' for n in self.slice.values()),2)
    def test_dict_mutation_class(self):
        self.trace("""
            class Tax:
                def __init__(self, rate):
                    self.rate = rate
                def charge(self, price):
                    return price*self.rate
            t=Tax(0.32)
            d = {'unused': 100}
            d['due'] = t.charge(26)
            print("cost", d['due'])
        """)
        self.assertIn('0.32',self.literals)
        self.assertIn('26',self.literals)
        self.assertNotIn('100',self.literals)
    def test_dict_key_selection(self):
        self.trace("""
            import math
            values={'a':3,'b':4,'unused':5}
            keys=['a','b']
            total=math.prod(values[k] for k in keys)
            print(total)
        """)
        self.assertEqual(self.root['value'],'12')
        self.assertNotIn('5',self.literals)
        self.assertTrue({'3','4'}<=self.literals)
    def test_file(self):
        self.trace("""
            from pathlib import Path
            import json
            with open('data.json') as f:
                x=json.load(f)['n']
            y=x*42
            Path('val.txt').write_text(str(y))
        """,{'data.json':'{"n":7}'})
        self.assertEqual(self.report['automatic'],'file')
        self.assertIn('42',self.literals)
        self.assertIn("'data.json'",self.literals)
    def test_no_output(self):
        self.trace("a=17\nb=19\nresult=a*b")
        self.assertEqual(self.report['automatic'],'expression')
        self.assertTrue({'17','19'}<=self.literals)
    def test_html_safety(self):
        self.trace('print("</script><img src=x onerror=alert(0)>")')
        self.assertNotIn('</script><img src=x',self.html)
    def test_no_duplicate_side_effects(self):
        self.trace("""
            class Counter:
                def __init__(self):self.n=0
                @property
                def next(self):
                    self.n += 1
                    return self.n
                def __repr__(self):
                    raise RuntimeError("repr must stay untouched")
            c=Counter()
            first=c.next
            assert c.n == 1 and first==1
            print(c.n,first)
        """)
    def test_short_circuit_exception(self):
        self.trace("""
            def oops():raise ValueError('x')
            def calc(a): return a+8
            try: oops()
            except ValueError: pass
            good=True
            result=(calc(6) if good else oops())
            print(result)
        """)
        self.assertTrue({'6','8','True'}<=self.literals)
        self.assertNotIn('oops()',self.expressions)
    def test_generators(self):
        self.trace("""
            def gen(n):
                for k in range(n):
                    yield k*7
            print(sum(gen(4)))
        """)
        self.assertTrue({'7','4'}<=self.literals,self.literals)
    def test_defaults_keywords_unpack(self):
        self.trace("""
            def calc(x,/,y=4,*,z=33):return x+y*z
            a,b=(7,12)
            print(calc(a,z=b))
        """)
        self.assertTrue({'7','4','12'}<=self.literals,self.literals)
        self.assertNotIn('33',self.literals)
    def test_slice_and_annotations(self):
        self.trace("""
            from __future__ import annotations
            def calc(x: int) -> list[Unknown]:
                return [1, 2, 3][1:x]
            print(calc(3),calc.__annotations__)
        """)
    def test_package(self):
        self.trace("""
            from shop.prices import calc
            print(calc(11))
        """,{'shop/__init__.py':'','shop/prices.py':'from .constants import RATE\ndef calc(n):return n*RATE','shop/constants.py':'RATE=9'})
        self.assertIn('9',self.literals)
        self.assertEqual(self.modules['shop.constants']['status'],'Python source')
    def test_dataclass(self):
        self.trace("""
            from dataclasses import dataclass
            @dataclass
            class A:
                cost: float
                def total(self, count):
                    return self.cost * count
            v=A(3.25)
            print(v.total(4))
        """)
        self.assertIn('3.25',self.literals)
        self.assertIn('4',self.literals)
    def test_async(self):
        self.trace("""
            import asyncio
            async def add(x):
                await asyncio.sleep(0)
                return x+17
            async def main():
                v=await add(22)
                print(v*5)
            asyncio.run(main())
        """)
        self.assertEqual(self.root['value'],'195')
        self.assertTrue({'17','22','5'}<=self.literals,self.literals)
    def test_error_status(self):
        self.trace("print('before')\nraise ValueError('bad')",expected=1)
        self.assertEqual(self.root['value'],'before')
        self.assertEqual(self.report['exitcode'],1)
        self.assertTrue(self.report['warnings'])
    def test_duplicate_stdout_via_write(self):
        self.trace("""
            import sys
            first=3*7
            duplicate=21
            sys.stdout.write(str(first))
            sys.stdout.write("\\n")
        """)
        self.assertTrue({'3','7'}<=self.literals)
        self.assertNotIn('21',self.literals)
    def test_third_party(self):
        self.trace("""
            from custom_math import fn
            print(fn(23))
        """,{'custom_math.py':"import math\ndef fn(n):return math.sqrt(n*2)"})
        self.assertTrue({'23','2'}<=self.literals)
        self.assertIn('math',self.modules)
    def test_nominal_arithmetic(self):
        self.trace("from math import log2\\nbase=8\\nanswer=(10+log2(base))*3\\nprint(f'{answer:.1f}')".replace('\\n','\n'))
        self.assertEqual(self.eq,"39.0 = round((10 + math.log2(8)) * 3, 1)")
    def test_associativity(self):
        self.trace("a = 16 / (4 / 2)\nb = (2 ** 3) ** 2\nprint(a+b)")
        self.assertEqual(self.eq,"72.0 = 16 / (4 / 2) + (2 ** 3) ** 2")
    def test_long_unrelated_processing(self):
        self.trace("seed=11\nfor i in range(1000): k=i*2\nprint(seed+7)",flags=("--max-nodes","150"))
        self.assertIn('11',self.literals)
        self.assertEqual(self.root['value'],'18')
    def test_file_and_inline(self):
        self.trace("print('first')\nprint(20*4)\nprint(30*3)")
        self.assertEqual(self.eq,'90 = 30 * 3')
    def test_script_arg_flags(self):
        self.trace("import sys\nprint(sys.argv[1:])",args=('--another','a b'))
        self.assertIn('a b',self.root['value'])

if __name__=='__main__':unittest.main()

