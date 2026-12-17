"""``python -m rightton``: the same as the ``rightton`` command (see rightton.cli)."""

import sys

from .cli import main

sys.exit(main())
