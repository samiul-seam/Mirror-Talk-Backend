from django.contrib.auth import get_user_model
from django.db.models import Exists, OuterRef, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, permissions, serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView
from django.conf import settings
import logging
from threading import Thread
from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import close_old_connections
from rest_framework.renderers import JSONRenderer
from account.models import CustomUser
from chat.models import Conversation, ChatMember, Message
from memory.models import Memory, MemoryCandidate
from friends.models import FriendRequest
from ai_service import answer_as_owner, answer_personal_assistant, extract_explicit_memories, extract_memories

logger = logging.getLogger(__name__)


class RegisterSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8)
    class Meta:
        model = CustomUser
        fields = ('id', 'username', 'email', 'full_name', 'password')
    def create(self, data):
        password = data.pop('password')
        if not data.get('email'):
            data['email'] = None
        return CustomUser.objects.create_user(password=password, **data)

class RegisterView(generics.CreateAPIView):
    permission_classes = [permissions.AllowAny]
    serializer_class = RegisterSerializer

class MeSerializer(serializers.ModelSerializer):
    class Meta:
        model = CustomUser
        fields = ('id', 'username', 'email', 'full_name', 'bio', 'date_joined')
        read_only_fields = ('id', 'username', 'email', 'date_joined')

class MeView(generics.RetrieveUpdateAPIView):
    serializer_class = MeSerializer
    def get_object(self): return self.request.user

class AIStatusView(APIView):
    def get(self, request):
        return Response({'llm_configured': bool(settings.LLM_API_KEY)})

class UsersView(generics.ListAPIView):
    class SearchUserSerializer(serializers.ModelSerializer):
        class Meta:
            model = CustomUser
            fields = ('id', 'username', 'full_name')

    serializer_class = SearchUserSerializer
    def get_queryset(self):
        q = self.request.query_params.get('q', '')
        return CustomUser.objects.exclude(pk=self.request.user.pk).filter(Q(username__icontains=q) | Q(full_name__icontains=q))[:50]

class ConversationSerializer(serializers.ModelSerializer):
    participants = serializers.SerializerMethodField()
    last_message = serializers.SerializerMethodField()
    ai_enabled = serializers.SerializerMethodField()
    pinned = serializers.SerializerMethodField()
    class Meta:
        model = Conversation
        fields = ('id', 'title', 'is_personal_ai', 'participants', 'last_message', 'last_message_at', 'ai_enabled', 'pinned')
    def get_participants(self, obj):
        return [{'id': u.id, 'username': u.username, 'full_name': u.full_name} for u in obj.members.all()]
    def get_last_message(self, obj):
        m = obj.messages.order_by('-created_at').first()
        return {'id': m.id, 'text': m.text, 'created_at': m.created_at, 'is_ai': m.is_ai} if m else None
    def get_ai_enabled(self, obj):
        return obj.memberships.filter(user=self.context['request'].user, ai_enabled=True).exists()
    def get_pinned(self, obj):
        return obj.memberships.filter(user=self.context['request'].user, pinned=True).exists()

class ConversationListCreateView(generics.ListCreateAPIView):
    serializer_class = ConversationSerializer
    def get_queryset(self):
        pinned = ChatMember.objects.filter(conversation_id=OuterRef('pk'), user=self.request.user, pinned=True)
        return Conversation.objects.filter(members=self.request.user).annotate(is_pinned=Exists(pinned)).order_by('-is_pinned', '-last_message_at', '-id')
    def create(self, request, *args, **kwargs):
        target = request.data.get('username')
        personal = bool(request.data.get('is_personal_ai', False))
        if personal:
            existing = Conversation.objects.filter(members=request.user, is_personal_ai=True).first()
            if existing: return Response(self.get_serializer(existing).data)
            convo = Conversation.objects.create(title='আমার ব্যক্তিগত AI', is_personal_ai=True)
            ChatMember.objects.create(conversation=convo, user=request.user)
        else:
            if not target: return Response({'detail': 'username required'}, status=400)
            other = get_object_or_404(CustomUser, username=target)
            if other == request.user: return Response({'detail': 'নিজের সাথে ইনবক্স খোলা যাবে না'}, status=400)
            convo = Conversation.objects.filter(is_personal_ai=False, members=request.user).filter(members=other).first()
            if not convo:
                convo = Conversation.objects.create(title=other.full_name or other.username)
                ChatMember.objects.bulk_create([ChatMember(conversation=convo, user=request.user), ChatMember(conversation=convo, user=other)])
        return Response(self.get_serializer(convo).data, status=201)

class MessageSerializer(serializers.ModelSerializer):
    sender_username = serializers.CharField(source='sender.username', read_only=True)
    class Meta:
        model = Message
        fields = ('id', 'sender', 'sender_username', 'text', 'is_ai', 'created_at')
        read_only_fields = ('sender', 'is_ai', 'created_at')

def broadcast_message(message):
    """Publish a JSON-safe message event to every socket in the inbox."""
    try:
        payload = JSONRenderer().render(MessageSerializer(message).data)
        import json
        async_to_sync(get_channel_layer().group_send)(
            f'conversation_{message.conversation_id}',
            {'type': 'message.event', 'message': json.loads(payload)},
        )
    except Exception:
        # Keep REST delivery working if Redis is temporarily unavailable.
        logger.exception('Could not broadcast message through Redis Channels')


def generate_ai_reply_in_background(conversation_id, source_message_id, owner_id, personal_ai):
    """Create the twin's answer after the sender's request has returned."""
    close_old_connections()
    try:
        convo = Conversation.objects.get(pk=conversation_id)
        source = Message.objects.select_related('sender').get(pk=source_message_id, conversation=convo)
        owner = CustomUser.objects.get(pk=owner_id, is_active=True)

        if not personal_ai:
            membership = convo.memberships.filter(user=owner, ai_enabled=True).first()
            if membership is None:
                return

        recent = list(
            convo.messages.select_related('sender')
            .exclude(pk=source.pk)
            .order_by('-created_at')[:12]
        )[::-1]
        history = [
            {
                'role': 'assistant' if (m.is_ai if personal_ai else m.sender_id == owner.id) else 'user',
                'content': m.text,
            }
            for m in recent
        ]

        if personal_ai:
            facts = extract_memories(owner, f'{owner.username}: {source.text}')
            facts.extend(extract_explicit_memories(source.text))
            unique_facts = list(dict.fromkeys(fact.strip() for fact in facts if fact.strip()))
            saved = []
            for fact in unique_facts:
                memory = Memory.objects.filter(owner=owner, text__iexact=fact).first()
                if memory is None:
                    memory = Memory.objects.create(owner=owner, text=fact, source_conversation=convo)
                saved.append(memory.text)
            reply_text = answer_personal_assistant(owner, source.text, history, saved_memories=saved)
        else:
            reply_text = answer_as_owner(owner, source.text, history)

        ai_message = Message.objects.create(
            conversation=convo,
            sender=owner,
            text=reply_text,
            is_ai=True,
        )
        convo.last_message_at = ai_message.created_at
        convo.save(update_fields=['last_message_at'])
        broadcast_message(ai_message)
    except Exception:
        logger.exception('Could not generate AI reply for message %s', source_message_id)
    finally:
        close_old_connections()


def dispatch_message(conversation_id, source_message_id, owner_id=None, personal_ai=False):
    """Broadcast the saved user message, then generate its reply if enabled."""
    close_old_connections()
    try:
        source = Message.objects.get(pk=source_message_id, conversation_id=conversation_id)
        broadcast_message(source)
        if owner_id is not None:
            generate_ai_reply_in_background(conversation_id, source_message_id, owner_id, personal_ai)
    except Exception:
        logger.exception('Could not dispatch message %s', source_message_id)
    finally:
        close_old_connections()


def start_message_dispatch(conversation_id, source_message_id, owner_id=None, personal_ai=False):
    Thread(
        target=dispatch_message,
        args=(conversation_id, source_message_id, owner_id, personal_ai),
        daemon=True,
        name=f'mirror-message-{source_message_id}',
    ).start()

class ConversationMessagesView(APIView):
    def get_conversation(self, request, pk):
        return get_object_or_404(Conversation, pk=pk, members=request.user)
    def get(self, request, pk):
        convo = self.get_conversation(request, pk)
        return Response(MessageSerializer(convo.messages.select_related('sender'), many=True).data)
    def post(self, request, pk):
        convo = self.get_conversation(request, pk)
        text = str(request.data.get('text', '')).strip()
        if not text: return Response({'detail': 'text required'}, status=400)
        if len(text) > 10000: return Response({'detail': 'message too long'}, status=400)
        msg = Message.objects.create(conversation=convo, sender=request.user, text=text)
        convo.last_message_at = timezone.now(); convo.save(update_fields=['last_message_at'])
        owner_id = None
        if convo.is_personal_ai:
            owner_id = request.user.id
        else:
            recipient = convo.members.exclude(pk=request.user.pk).first()
            membership = convo.memberships.filter(user=recipient).first()
            if recipient and membership and membership.ai_enabled:
                owner_id = recipient.id
        start_message_dispatch(convo.id, msg.id, owner_id, convo.is_personal_ai)
        return Response([MessageSerializer(msg).data], status=201)

class LearnView(APIView):
    def post(self, request, pk):
        convo = get_object_or_404(Conversation, pk=pk, members=request.user, is_personal_ai=False)
        watermark = convo.memberships.get(user=request.user).last_processed_message_id
        messages = list(convo.messages.filter(id__gt=watermark).order_by('id'))
        if not messages: return Response({'created': 0, 'detail': 'নতুন মেসেজ নেই'})
        transcript = '\n'.join(
            f"{'OWNER' if m.sender_id == request.user.id else 'OTHER'}: {m.text}"
            for m in messages
        )
        found = extract_memories(request.user, transcript)
        found.extend(
            fact
            for message in messages
            if message.sender_id == request.user.id and not message.is_ai
            for fact in extract_explicit_memories(message.text)
        )
        found = list(dict.fromkeys(fact.strip() for fact in found if fact.strip()))
        saved = []
        for fact in found:
            memory = Memory.objects.filter(owner=request.user, text__iexact=fact).first()
            if memory is None:
                memory = Memory.objects.create(owner=request.user, text=fact, source_conversation=convo)
            saved.append(memory)
        convo.memberships.filter(user=request.user).update(last_processed_message_id=messages[-1].id)
        return Response({'created': len(saved), 'memories': [{'id': m.id, 'text': m.text} for m in saved], 'needs_llm_key': not bool(settings.LLM_API_KEY)})

class ConversationToggleAIView(APIView):
    def post(self, request, pk):
        convo = get_object_or_404(Conversation, pk=pk, members=request.user, is_personal_ai=False)
        member = convo.memberships.get(user=request.user)
        member.ai_enabled = not member.ai_enabled; member.save(update_fields=['ai_enabled'])
        return Response({'ai_enabled': member.ai_enabled})

class ConversationPinView(APIView):
    def post(self, request, pk):
        convo = get_object_or_404(Conversation, pk=pk, members=request.user)
        member = convo.memberships.get(user=request.user)
        member.pinned = not member.pinned
        member.save(update_fields=['pinned'])
        return Response({'pinned': member.pinned})

class CandidateView(APIView):
    def get(self, request, pk=None):
        rows = MemoryCandidate.objects.filter(owner=request.user).order_by('-created_at')
        return Response([{'id': c.id, 'text': c.text, 'conversation_id': c.conversation_id} for c in rows])
    def post(self, request, pk=None):
        if pk is None: return Response({'detail': 'candidate id required'}, status=400)
        candidate = get_object_or_404(MemoryCandidate, pk=pk, owner=request.user)
        text = str(request.data.get('text', candidate.text)).strip()
        if not text: return Response({'detail': 'text required'}, status=400)
        memory = Memory.objects.create(owner=request.user, text=text, source_conversation=candidate.conversation)
        candidate.delete()
        return Response(MemorySerializer(memory).data, status=201)
    def delete(self, request, pk=None):
        if pk is None: return Response({'detail': 'candidate id required'}, status=400)
        get_object_or_404(MemoryCandidate, pk=pk, owner=request.user).delete()
        return Response(status=204)

class MemoriesView(generics.ListCreateAPIView):
    def get_queryset(self): return Memory.objects.filter(owner=self.request.user).order_by('-updated_at')
    def get_serializer_class(self): return MemorySerializer
    def perform_create(self, serializer): serializer.save(owner=self.request.user)

class MemorySerializer(serializers.ModelSerializer):
    class Meta:
        model = Memory
        fields = ('id', 'text', 'created_at', 'updated_at')
        read_only_fields = ('id', 'created_at', 'updated_at')

class MemoryDetailView(generics.RetrieveUpdateDestroyAPIView):
    serializer_class = MemorySerializer
    def get_queryset(self): return Memory.objects.filter(owner=self.request.user)

class FriendRequestsView(APIView):
    def get(self, request):
        rows = FriendRequest.objects.filter(Q(from_user=request.user) | Q(to_user=request.user)).select_related('from_user', 'to_user')
        return Response([{'id': r.id, 'from': r.from_user.username, 'to': r.to_user.username, 'status': r.status} for r in rows])
    def post(self, request):
        other = get_object_or_404(CustomUser, username=request.data.get('username'))
        if other == request.user: return Response({'detail': 'invalid user'}, status=400)
        row, created = FriendRequest.objects.get_or_create(from_user=request.user, to_user=other)
        return Response({'id': row.id, 'status': row.status}, status=201 if created else 200)

class FriendRequestActionView(APIView):
    def post(self, request, pk, action):
        row = get_object_or_404(FriendRequest, pk=pk)
        if row.to_user_id != request.user.id or row.status != 'pending': return Response({'detail': 'not allowed'}, status=403)
        if action not in ('accept', 'reject'): return Response({'detail': 'unknown action'}, status=404)
        row.status = 'accepted' if action == 'accept' else 'rejected'; row.responded_at = timezone.now(); row.save()
        if action == 'accept':
            convo = Conversation.objects.create(title=row.from_user.full_name or row.from_user.username)
            ChatMember.objects.bulk_create([ChatMember(conversation=convo, user=row.from_user), ChatMember(conversation=convo, user=row.to_user)])
        return Response({'status': row.status})
