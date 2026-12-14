from django.urls import path

from . import views

urlpatterns = [
    path('teams/', views.MakeTeam.as_view()),
    path('teams/join/', views.JoinTeam.as_view()),
    path('teams/<str:code>/', views.OneTeam.as_view()),
    path('teams/<str:code>/submit/', views.SubmitTeam.as_view()),
    path('teams/<str:code>/leave/', views.Leave.as_view()),
    path('teams/<str:code>/log/', views.TeamLog.as_view()),
    path('teams/<str:code>/close/', views.CloseTeam.as_view()),
    path('assignments/<int:pk>/board/', views.Board.as_view()),
]
