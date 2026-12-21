from django.db import IntegrityError
from django.db.models import ProtectedError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler


def api_exception_handler(exc, context):
    """
    DRF's handler, plus: a database constraint violation (e.g. a duplicate
    jersey number or overlapping squad stints) becomes a 400 instead of a 500.
    """
    response = exception_handler(exc, context)
    if response is None and isinstance(exc, ProtectedError):
        return Response(
            {"detail": "This record is used elsewhere and cannot be deleted. "
                       "Deactivate, close or cancel it instead."},
            status=status.HTTP_409_CONFLICT,
        )
    if response is None and isinstance(exc, IntegrityError):
        constraint = getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)
        detail = "This change conflicts with existing data."
        if constraint:
            detail = f"{detail} (constraint: {constraint})"
        return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)
    return response
