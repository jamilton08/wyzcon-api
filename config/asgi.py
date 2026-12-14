"""One process serves both the HTTP API and the team websockets."""
import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
http = get_asgi_application()          # sets Django up; the imports below need that done first

from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402
from django.conf import settings  # noqa: E402

from teams.routing import websocket_urlpatterns  # noqa: E402


class SiteOriginOnly:
    """Only pages on the Wyzcon site may open a team socket. A browser always says which page is asking."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        origin = dict(scope.get('headers') or []).get(b'origin', b'').decode('latin1')
        if origin not in settings.SITE_ORIGINS:
            await receive()                                   # the connect request
            await send({'type': 'websocket.close', 'code': 4403})
            return
        return await self.app(scope, receive, send)


application = ProtocolTypeRouter({
    'http': http,
    'websocket': SiteOriginOnly(URLRouter(websocket_urlpatterns)),
})
