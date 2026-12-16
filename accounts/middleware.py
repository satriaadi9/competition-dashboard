from functools import wraps

from django.conf import settings
from django.core.exceptions import PermissionDenied

from .models import User


class ViewerMiddleware:
    """request.viewer is whose access applies: the user, or the person a superadmin is viewing as."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.viewer = request.user
        request.viewing_as = None
        if request.user.is_authenticated and request.user.is_superadmin:
            other_id = request.session.get("view_as")
            if other_id:
                other = User.objects.filter(pk=other_id).first()
                if other:
                    request.viewer = request.viewing_as = other
                else:
                    del request.session["view_as"]
        return self.get_response(request)


NAV_PAGES = [
    ("overview", "Overview"), ("prodi", "Prodi"), ("competitions", "Competitions"), ("students", "Students"),
    ("supervisors", "Supervisors"), ("simkatmawa", "Simkatmawa"), ("forecast", "Forecast"), ("recommendations", "Recommendations"),
    ("data", "Data"),
]  # fmt: skip
NAV_ADMIN = [
    ("import_list", "Import"), ("mappings", "Names"), ("user_list", "Users"), ("settings", "Settings"),
    ("audit_log", "Log"),
]  # fmt: skip


def viewer_context(request):
    return {
        "viewer": getattr(request, "viewer", None),
        "viewing_as": getattr(request, "viewing_as", None),
        "nav_pages": NAV_PAGES,
        "nav_admin": NAV_ADMIN,
        "google_ready": settings.GOOGLE_READY,
    }


def superadmin_required(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not request.viewer.is_authenticated or not request.viewer.is_superadmin:
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return wrapped
