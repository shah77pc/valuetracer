# ValueTracer

A correct-looking number can hide a surprising chain of calculations. With ValueTracer, I wanted a dependency-free way to run a trusted Python calculation and inspect the observed dependencies behind its output in a self-contained offline HTML report.

## Try the synthetic invoice example

From the cloned repository root, use the same Python interpreter and installed dependencies as the trusted target script. ValueTracer itself is dependency-free:

```sh
python trace_value.py --scope project --out demo-output examples/invoice.py 2
```

The synthetic invoice script should print `Invoice total 68.04` to standard output (12.5% discount, quantity 2, and 8% tax). Open `demo-output/index.html` in a local browser. My report writer also creates `demo-output/equation.txt`, `demo-output/trace.txt`, and `demo-output/trace.json`. Review generated reports before sharing because they can contain code and runtime values.

I included a sanitized archived report at `demo/invoice-report.html` and captured the actual [invoice demo screenshot](demo/invoice-demo.png) from it in an isolated browser. This is a synthetic example, not a live customer report or a performance benchmark.

![ValueTracer's synthetic invoice report, showing the calculation and its observed dependencies](demo/invoice-demo.png)

I designed the report to support output history, individual values and branches, upstream inputs, and library inventory. My report exports a one-line arithmetic representation, a textual trace and a JSON dependency graph. I open it at the most recent nonblank stdout write. My tracer retains original stdout and writes its summary to stderr.

## Tests and portable build

```sh
python -m unittest discover -s tests
python build.py
python ValueTracer.pyz --scope project --out demo-output examples/invoice.py 2
```

Run these commands from the repository root. The build uses the Python standard library and writes `ValueTracer.pyz` beside `build.py`; the generated archive is not committed. I supplied tests covering synthetic calculations, imports, mutation and branching, generators, exceptions, async code, and output/report handling.

On December 30, 2026, I validated the current source on Windows with Python 3.12.13: all 25 unittest cases passed. I also ran the synthetic invoice directly, through `trace_value.py`, and through the newly built `ValueTracer.pyz`. All three printed `Invoice total 68.04`; both traced runs generated the four expected report files and recorded 58 linked events with identical equations. These are synthetic fixture checks, not performance benchmarks.

My archived version identifies itself as 1.0.0, and its captured example used Python 3.15.2. The fresh validation establishes the tested behavior on Python 3.12.13; I have not established a minimum supported Python version or rerun the full suite on other versions.

## Safety and implementation limits

My tracer runs the target normally, including its side effects. Only trace your own trusted scripts in an appropriate local environment. My reports can contain code, values, paths, or other sensitive data; review them before sharing. I do not cover all Python execution mechanisms: native extensions, preloaded modules, custom loaders, dynamic source, separate child processes and some interleavings or mutations may form boundaries or partial traces. Compare results against normal execution before relying on them. My trace instrumentation can increase memory use. Local report files at a selected output location can be replaced by another run.

I included the generic tracing core and a synthetic invoice demonstration in this repository. I did not include user-generated traces or build artifacts. No license is specified; the repository does not grant additional redistribution rights.