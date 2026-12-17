import time
from functools import wraps

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.core.exceptions import PermissionDenied
from django.dispatch import receiver

from .models import User, audit


@receiver(user_logged_in)
def signed_in(request, user, **kwargs):
    request.session["since"] = int(time.time())
    here = request.resolver_match.url_name if request.resolver_match else ""
    audit(user, "sign in", detail="with a local link" if here == "local_login" else "")


@receiver(user_logged_out)
def signed_out(request, user, **kwargs):
    if user:
        everywhere = bool(request.POST.get("everywhere"))
        if everywhere:
            user.end_sessions()
        audit(user, "sign out", detail="on all devices" if everywhere else "")


class ViewerMiddleware:
    """request.viewer is whose access applies: the user, or the person a superadmin is viewing as."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated and time.time() - request.session.get("since", 0) > settings.SESSION_MAX_AGE:
            logout(request)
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
    ("supervisors", "Supervisors"), ("simkatmawa", "Simkatmawa"), ("incentive", "Incentive"), ("forecast", "Forecast"), ("recommendations", "Recommendations"),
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
        "idle_seconds": settings.SESSION_COOKIE_AGE,
    }


def _only(allowed):
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not request.viewer.is_authenticated or not allowed(request.viewer):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return wrapped

    return decorator


superadmin_required = _only(lambda viewer: viewer.is_superadmin)
incentive_required = _only(lambda viewer: viewer.manages_incentive)
