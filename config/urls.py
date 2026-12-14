from django.http import JsonResponse
from django.urls import include, path


def health(request):
    return JsonResponse({'ok': True})


def not_found(request, exception=None):
    return JsonResponse({'detail': 'Not found.'}, status=404)


def server_error(request):
    return JsonResponse({'detail': 'Something went wrong on the server.'}, status=500)


handler404 = not_found
handler500 = server_error

urlpatterns = [
    path('api/health/', health),
    path('api/', include('accounts.urls')),
    path('api/', include('assignments.urls')),
    path('api/', include('courses.urls')),
]
