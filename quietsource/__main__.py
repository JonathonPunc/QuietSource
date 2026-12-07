import sys

from .hardening import no_core_dumps

no_core_dumps()  # before anything decrypted is in memory

from .cli import main  # noqa: E402

sys.exit(main())
