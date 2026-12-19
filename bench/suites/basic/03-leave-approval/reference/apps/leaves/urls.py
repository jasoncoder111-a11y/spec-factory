"""휴가 API URL — 참고 구현."""

from django.urls import path
from rest_framework.routers import SimpleRouter

from apps.leaves.api import BalanceView, LeaveViewSet

router = SimpleRouter()
router.register("leaves", LeaveViewSet, basename="leave")
urlpatterns = [*router.urls, path("balance/", BalanceView.as_view())]
