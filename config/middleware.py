from django.conf import settings
from django.http import JsonResponse

UNSAFE = {'POST', 'PUT', 'PATCH', 'DELETE'}


class OriginGate:
    """Turn away a write that a browser sends from a page that is not the Wyzcon site.

    Browsers put the calling page's address in the Origin header. CORS already stops another
    site from reading answers; this also stops it from sending. A request with no Origin (a
    script, a test, a health check) is not from a browser page and is judged by its sign-in.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        origin = request.headers.get('Origin')
        if origin and request.method in UNSAFE and origin not in settings.SITE_ORIGINS:
            return JsonResponse({'detail': 'This address may not use the Wyzcon Worlds API.'}, status=403)
        return self.get_response(request)
