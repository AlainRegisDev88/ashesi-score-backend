"""Upload a picture, and serve it back.

POST /api/v1/images/      (any Admin or Super Admin; multipart field "file") -> {"url": ...}
GET  /api/v1/images/<id>/ (public) -> the picture, cached for a year (an id never changes).

The URL returned is relative to the API's address; put it in a team's logo, a
player's photo or a competition's logo.
"""

import io

from django.http import Http404, HttpResponse
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from PIL import Image as PILImage
from PIL import ImageOps, UnidentifiedImageError
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.parsers import MultiPartParser
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response

from .models import Image

MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_SIDE = 512
PILImage.MAX_IMAGE_PIXELS = 40_000_000  # refuse decompression bombs


@extend_schema(request={"multipart/form-data": {"type": "object", "properties": {
    "file": {"type": "string", "format": "binary"}}}}, responses=OpenApiTypes.OBJECT)
@api_view(["POST"])
@permission_classes([IsAuthenticated])
@parser_classes([MultiPartParser])
def upload_image(request):
    if request.user.role not in ("ADMIN", "SUPER_ADMIN"):
        raise PermissionDenied("Only Admins can upload pictures.")
    f = request.FILES.get("file")
    if f is None:
        raise ValidationError({"file": "Choose a picture to upload."})
    if f.size > MAX_UPLOAD_BYTES:
        raise ValidationError({"file": "That picture is too big (8 MB at most)."})
    try:
        src = PILImage.open(f)
        src.load()
    except (UnidentifiedImageError, OSError, PILImage.DecompressionBombError) as exc:
        raise ValidationError({"file": "That file isn't a picture we can read."}) from exc
    pic = ImageOps.exif_transpose(src)
    pic = pic.convert("RGBA" if "A" in pic.getbands() or pic.mode == "P" else "RGB")
    pic.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    pic.save(out, format="WEBP", quality=82, method=4)
    img = Image.objects.create(data=out.getvalue(), width=pic.width, height=pic.height,
                               uploaded_by=request.user)
    return Response({"url": img.url, "width": img.width, "height": img.height}, status=201)


@extend_schema(responses={(200, "image/webp"): OpenApiTypes.BINARY})
@api_view(["GET"])
@permission_classes([AllowAny])
def serve_image(request, image_id):
    img = Image.objects.filter(pk=image_id).first()
    if img is None:
        raise Http404
    resp = HttpResponse(bytes(img.data), content_type=img.content_type)
    resp["Cache-Control"] = "public, max-age=31536000, immutable"
    resp["Cross-Origin-Resource-Policy"] = "cross-origin"
    return resp
