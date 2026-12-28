"""Interface facultative. Une configuration absente laisse Marin fonctionner sur Discord seul."""
import asyncio
import logging
import os

from interactions import Extension, listen

LOGGER = logging.getLogger(__name__)


class FantasyWeb(Extension):
    def __init__(self, bot):
        self.bot = bot
        self.runner = None

    @listen()
    async def on_startup(self):
        if not os.getenv("FANTASY_WEB_URL") or self.runner:
            return
        try:
            from fantasy_web import start
            self.runner = await start(self.bot)
        except Exception:
            LOGGER.exception("Démarrage du site Fantasy impossible, Discord reste disponible.")

    def drop(self):
        if self.runner:
            asyncio.create_task(self.runner.cleanup())
        super().drop()


def setup(bot):
    FantasyWeb(bot)
