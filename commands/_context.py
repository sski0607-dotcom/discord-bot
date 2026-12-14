"""Shared dynamic references used by command modules."""
import momo_app as _momo_app


class _BotProxy:
    """Resolve the current app bot at call time (supports test/runtime replacement)."""

    def __getattr__(self, name):
        return getattr(_momo_app.bot, name)


bot = _BotProxy()
