"""Allow ``python -m cortex_doctor`` invocation."""
import sys

from cortex_doctor.cli import main

if __name__ == "__main__":
    sys.exit(main())
