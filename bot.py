"""MOMO bot launcher and backwards-compatible import shim."""
import os
import sys
import momo_app as _momo_app

if __name__ == "__main__":
    _momo_app.keep_alive()
    _momo_app.bot.run(os.getenv("DISCORD_TOKEN"))
else:
    # Keep `import bot as B` integrations and existing tests working.
    sys.modules[__name__] = _momo_app
