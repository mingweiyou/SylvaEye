"""Alternative elevation provider, using the same validation and snapshot format."""

import sys
from scripts.collect import SITES, collect

if __name__ == "__main__":
    for key in sys.argv[1:] or SITES:
        collect(key, "openmeteo")
