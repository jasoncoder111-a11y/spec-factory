"""소모품 API URL — 참고 구현."""

from rest_framework.routers import SimpleRouter

from apps.supplies.api import SupplyViewSet

router = SimpleRouter()
router.register("supplies", SupplyViewSet, basename="supply")
urlpatterns = router.urls
