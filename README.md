# ValueTracer

A correct-looking number can hide a surprising chain of calculations. With ValueTracer, I wanted a dependency-free way to run a trusted Python calculation and inspect the observed dependencies behind its output in a self-contained offline HTML report.

## Try the synthetic invoice example

From the project directory, using your Python interpreter:

```sh
python trace_value.py --scope project --out demo-output examples/invoice.py 2
```

Open `demo-output/index.html` in a browser. I included a sanitized output from the archived synthetic invoice example in `demo/invoice-report.html`; it records a total of 68.04. I use no live customer information. I included the actual [invoice demo screenshot](demo/invoice-demo.png), captured by rendering the archived report in an isolated browser.

![ValueTracer's synthetic invoice report, showing the calculation and its observed dependencies](demo/invoice-demo.png)

I designed the report to support output history, individual values and branches, upstream inputs, and library inventory. My report exports a one-line arithmetic representation, a textual trace and a JSON dependency graph. I open it at the most recent nonblank stdout write. My tracer retains original stdout and writes its summary to stderr.

## Tests and portable build

```sh
python -m unittest discover -s tests
python build.py
python ValueTracer.pyz --scope project --out demo-output examples/invoice.py 2
```

I supplied tests covering synthetic calculations, imports, mutation and branching, generators, exceptions, async code, and output/report handling. My archived version identifies itself as 1.0.0. Its captured example used Python 3.15.2; this package review did not independently execute the tests or verify compatibility with other Python releases.

## Safety and implementation limits

My tracer runs the target normally, including its side effects. Only trace your own trusted scripts in an appropriate local environment. My reports can contain code, values, paths, or other sensitive data; review them before sharing. I do not cover all Python execution mechanisms: native extensions, preloaded modules, custom loaders, dynamic source, separate child processes and some interleavings or mutations may form boundaries or partial traces. Compare results against normal execution before relying on them. My trace instrumentation can increase memory use. Local report files at a selected output location can be replaced by another run.

I included the generic tracing core and a synthetic invoice demonstration in this repository. I did not include user-generated traces or build artifacts. No license is specified; the repository does not grant additional redistribution rights.