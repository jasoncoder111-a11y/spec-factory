from django.http import HttpRequest, HttpResponse
from django.views.decorators.csrf import csrf_exempt, csrf_protect


# ruleid: sf-csrf-exempt
@csrf_exempt
def bad(request: HttpRequest) -> HttpResponse:
    return HttpResponse("")


# ruleid: sf-csrf-exempt
bad_view = csrf_exempt(lambda request: HttpResponse(""))


# ok: sf-csrf-exempt
@csrf_protect
def good(request: HttpRequest) -> HttpResponse:
    return HttpResponse("")
