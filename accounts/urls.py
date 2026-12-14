from django.urls import path

from . import views

urlpatterns = [
    path('auth/signup/', views.Signup.as_view()),
    path('auth/login/', views.Login.as_view()),
    path('auth/logout/', views.Logout.as_view()),
    path('auth/me/', views.Me.as_view()),
    path('auth/password/forgot/', views.ForgotPassword.as_view()),
    path('auth/password/reset/', views.ResetPassword.as_view()),
    path('key/', views.Key.as_view()),
]
