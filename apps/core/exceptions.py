from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.db.models import ProtectedError
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import exception_handler


def api_exception_handler(exc, context):
    """Turn database-level rule violations into 400/409 responses instead of 500s.

    ProtectedError subclasses IntegrityError, so it must be checked first.
    """
    if isinstance(exc, ProtectedError):
        return Response(
            {"detail": "This record has history and can't be deleted. "
                       "Deactivate, end or cancel it instead."},
            status=status.HTTP_409_CONFLICT)
    if isinstance(exc, IntegrityError):
        message = str(exc).split("\n")[0]
        return Response({"detail": "This change breaks a data rule.", "db_error": message},
                        status=status.HTTP_400_BAD_REQUEST)
    if isinstance(exc, DjangoValidationError):
        detail = exc.message_dict if hasattr(exc, "error_dict") else {"detail": exc.messages}
        return Response(detail, status=status.HTTP_400_BAD_REQUEST)
    return exception_handler(exc, context)
