from django.urls import re_path

from .consumers import TeamConsumer

websocket_urlpatterns = [re_path(r'^ws/team/(?P<code>[A-Za-z0-9-]{3,7})/$', TeamConsumer.as_asgi())]
