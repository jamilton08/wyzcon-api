from django.urls import path

from . import views

urlpatterns = [
    path('a/<str:code>/', views.OpenAssignment.as_view()),
    path('a/<str:code>/submissions/', views.Submit.as_view()),
    path('assignments/', views.Assignments.as_view()),
    path('assignments/<int:pk>/', views.OneAssignment.as_view()),
    path('assignments/<int:pk>/submissions/', views.Submissions.as_view()),
]
