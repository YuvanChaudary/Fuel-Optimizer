"""Thin DRF API views for route fuel optimization."""

from __future__ import annotations

from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.api.serializers import OptimizeRouteRequestSerializer
from apps.routing.services.optimize_service import OptimizeRouteService


class OptimizeFuelRouteView(APIView):
    """Handle ``POST /api/v1/optimize/`` requests."""

    def post(self, request: Request) -> Response:
        """Validate request, delegate optimization, and return canonical JSON."""
        serializer = OptimizeRouteRequestSerializer(data=request.data)
        validated_req = serializer.to_internal_value(request.data)

        service = self.get_optimize_service()
        payload = service.optimize(validated_req)
        return Response(payload, status=status.HTTP_200_OK)

    def get_optimize_service(self) -> OptimizeRouteService:
        """Build optimization orchestrator using configured defaults."""
        return OptimizeRouteService()
