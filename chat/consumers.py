from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer


@database_sync_to_async
def _is_member(conversation_id, user_id):
    from .models import ChatMember
    return ChatMember.objects.filter(conversation_id=conversation_id, user_id=user_id).exists()


class ConversationConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        self.conversation_id = self.scope['url_route']['kwargs']['conversation_id']
        user = self.scope.get('user')
        if not user or not user.is_authenticated or not await _is_member(self.conversation_id, user.id):
            await self.close(code=4403)
            return
        self.group_name = f'conversation_{self.conversation_id}'
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

    async def disconnect(self, close_code):
        if hasattr(self, 'group_name'):
            await self.channel_layer.group_discard(self.group_name, self.channel_name)

    async def message_event(self, event):
        await self.send_json({'type': 'message.new', 'message': event['message']})
