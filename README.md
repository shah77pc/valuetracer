# ValueTracer

An experimental, dependency-free Python value-provenance tool. Run a trusted Python calculation and inspect the observed dependencies behind its output in a self-contained offline HTML report.

## Try the synthetic invoice example

From the project directory, using your Python interpreter:

```sh
python trace_value.py --scope project --out demo-output examples/invoice.py 2
```

Open `demo-output/index.html` in a browser. A sanitized output from the archived synthetic invoice example is included in `demo/invoice-report.html`; it records a total of 68.04. No live customer information is used. The archived report was rendered in an isolated browser to capture the included actual [invoice demo screenshot](demo/invoice-demo.png).

The report supports output history, individual values and branches, upstream inputs, and library inventory. It exports a one-line arithmetic representation, a textual trace and a JSON dependency graph. It opens at the most recent nonblank stdout write. The tracer retains original stdout and writes its summary to stderr.

## Tests and portable build

```sh
python -m unittest discover -s tests
python build.py
python ValueTracer.pyz --scope project --out demo-output examples/invoice.py 2
```

The supplied tests cover synthetic calculations, imports, mutation and branching, generators, exceptions, async code, and output/report handling. The archived version identifies itself as 1.0.0. Its captured example used Python 3.15.2; this package review did not independently execute the tests or verify compatibility with other Python releases.

## Safety and implementation limits

The target runs normally, including its side effects. Only trace your own trusted scripts in an appropriate local environment. Reports can contain code, values, paths, or other sensitive data; review them before sharing. The tracer does not cover all Python execution mechanisms: native extensions, preloaded modules, custom loaders, dynamic source, separate child processes and some interleavings or mutations may form boundaries or partial traces. Compare results against normal execution before relying on them. Trace instrumentation can increase memory use. Local report files at a selected output location can be replaced by another run.

The repository contains the generic tracing core and a synthetic invoice demonstration. User-generated traces and build artifacts are not included. No license is specified; the repository does not grant additional redistribution rights.