from django.urls import path

from . import views

urlpatterns = [
    path('courses/', views.Courses.as_view()),
    path('courses/<int:pk>/', views.OneCourse.as_view()),
]
