from django.urls import path
from .views import RegisterView, MeView, AIStatusView, UsersView, ConversationListCreateView, ConversationMessagesView, LearnView, ConversationToggleAIView, ConversationPinView, MemoriesView, MemoryDetailView, CandidateView, FriendRequestsView, FriendRequestActionView

urlpatterns = [
    path('auth/register/', RegisterView.as_view()), path('users/me/', MeView.as_view()), path('users/', UsersView.as_view()), path('ai/status/', AIStatusView.as_view()),
    path('conversations/', ConversationListCreateView.as_view()), path('conversations/<int:pk>/messages/', ConversationMessagesView.as_view()),
    path('conversations/<int:pk>/learn/', LearnView.as_view()), path('memories/', MemoriesView.as_view()), path('memories/<int:pk>/', MemoryDetailView.as_view()),
    path('conversations/<int:pk>/toggle-ai/', ConversationToggleAIView.as_view()), path('conversations/<int:pk>/pin/', ConversationPinView.as_view()), path('memory-candidates/', CandidateView.as_view()), path('memory-candidates/<int:pk>/', CandidateView.as_view()),
    path('friend-requests/', FriendRequestsView.as_view()), path('friend-requests/<int:pk>/<str:action>/', FriendRequestActionView.as_view()),
]
