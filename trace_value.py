"""Use the same interpreter and packages as the target."""
from valuetracer.__main__ import main

if __name__ == '__main__':
    raise SystemExit(main())

