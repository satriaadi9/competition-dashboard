from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from django.shortcuts import render

from .models import User, audit


class AllowlistAdapter(DefaultSocialAccountAdapter):
    """Lets in only active users that the superadmin has already added."""

    def is_open_for_signup(self, request, sociallogin):
        return False

    def pre_social_login(self, request, sociallogin):
        data = sociallogin.account.extra_data
        email = (data.get("email") or "").strip().lower()
        verified = data.get("email_verified", data.get("verified_email")) is True
        user = User.objects.filter(email=email, is_active=True).first() if verified and email else None

        allowed = user is not None
        if allowed and sociallogin.is_existing and sociallogin.user.pk != user.pk:
            allowed = False
        if allowed and request.user.is_authenticated and request.user.pk != user.pk:
            allowed = False
        if not allowed:
            audit(None, "login refused", email or "no verified email")
            raise ImmediateHttpResponse(render(request, "no_access.html", {"email": email}, status=403))

        if not user.full_name and data.get("name"):
            user.full_name = data["name"][:200]
            user.save(update_fields=["full_name"])
        if not sociallogin.is_existing:
            sociallogin.connect(request, user)
