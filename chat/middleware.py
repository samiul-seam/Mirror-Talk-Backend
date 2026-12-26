from urllib.parse import parse_qs
from channels.db import database_sync_to_async
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError
from rest_framework_simplejwt.tokens import AccessToken
from django.contrib.auth import get_user_model


@database_sync_to_async
def _user_from_token(raw_token):
    try:
        token = AccessToken(raw_token)
        return get_user_model().objects.get(pk=token['user_id'], is_active=True)
    except (InvalidToken, TokenError, get_user_model().DoesNotExist, KeyError, ValueError):
        return None


class JwtAuthMiddleware:
    """Authenticate WebSockets with the same short-lived JWT as the REST API."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        query = parse_qs(scope.get('query_string', b'').decode())
        token = (query.get('token') or [None])[0]
        user = await _user_from_token(token) if token else None
        if not user:
            await send({'type': 'websocket.close', 'code': 4401})
            return
        scope['user'] = user
        await self.app(scope, receive, send)
