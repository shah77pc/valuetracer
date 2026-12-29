"""Rebuild the portable zipapp using only the standard library."""
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parent
artifact = root / "ValueTracer.pyz"
with ZipFile(artifact.with_suffix(".tmp"),"w",compression=ZIP_DEFLATED) as bundle:
    bundle.writestr("__main__.py","from valuetracer.__main__ import main\nraise SystemExit(main())\n")
    for path in sorted((root/"valuetracer").iterdir()):
        if path.suffix in (".html",".py"):
            bundle.write(path,path.relative_to(root))
artifact.with_suffix(".tmp").replace(artifact)
print(artifact)
