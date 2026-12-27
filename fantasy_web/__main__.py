"""Démo locale en mémoire, sans accès à Discord et sans connexion PostgreSQL."""
from aiohttp import web
from . import demo_app, listen_port


async def home(request):
    raise web.HTTPFound("/demo")


if __name__ == "__main__":
    app = demo_app()
    app.router.add_get("/", home)
    web.run_app(app, host="127.0.0.1", port=listen_port(), reuse_address=False, reuse_port=False,
                access_log=None)
