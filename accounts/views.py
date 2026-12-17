from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_not_required
from django.core import signing
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from catalog.models import Faculty, Program

from .middleware import superadmin_required
from .models import AuditLog, Scope, User, audit

SALT = "local-login"


def make_login_token(user):
    # last_login is part of the token, so a link stops working once it has been used.
    return signing.dumps([user.pk, str(user.last_login)], salt=SALT)


@login_not_required
@never_cache
def local_login(request, token):
    """Sign in with a link printed by 'manage.py login_link'."""
    if not settings.LOCAL_LOGIN_LINKS:
        raise Http404
    try:
        pk, last_login = signing.loads(token, salt=SALT, max_age=600)
    except signing.BadSignature:
        raise Http404
    user = User.objects.filter(pk=pk, is_active=True).first()
    if not user or str(user.last_login) != last_login:
        raise Http404
    login(request, user, backend=settings.AUTHENTICATION_BACKENDS[0])
    return redirect("overview")


def keep_session(request):
    """Called by "Stay signed in". Any request renews the session, so there is nothing to do."""
    return HttpResponse(status=204)


class UserForm(forms.ModelForm):
    programs = forms.ModelMultipleChoiceField(
        Program.objects.select_related("faculty"), required=False, widget=forms.CheckboxSelectMultiple, label="Prodi"
    )
    faculties = forms.ModelMultipleChoiceField(
        Faculty.objects.all(), required=False, widget=forms.CheckboxSelectMultiple, label="Faculty"
    )

    class Meta:
        model = User
        fields = ["email", "full_name", "role", "is_active"]
        labels = {"email": "Google email", "full_name": "Name", "is_active": "Can sign in"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.fields["programs"].initial = [s.program_id for s in self.instance.scopes.all() if s.program_id]
            self.fields["faculties"].initial = [s.faculty_id for s in self.instance.scopes.all() if s.faculty_id]

    def clean_email(self):
        return self.cleaned_data["email"].strip().lower()

    def clean(self):
        data = super().clean()
        if data.get("role") in (User.Role.ADMIN, User.Role.VIEWER) and not (data.get("programs") or data.get("faculties")):
            raise forms.ValidationError("Choose at least one prodi or faculty for this person.")
        others = User.objects.filter(role=User.Role.SUPERADMIN, is_active=True).exclude(pk=self.instance.pk)
        stays = data.get("role") == User.Role.SUPERADMIN and data.get("is_active")
        if self.instance.pk and not stays and not others.exists():
            raise forms.ValidationError("This is the only superadmin. Add another one first.")
        return data

    @transaction.atomic
    def save(self, commit=True):
        new = self.instance.pk is None
        if new:
            self.instance.set_unusable_password()
        elif "email" in self.changed_data:
            # The old Google account must not keep access under the new email.
            self.instance.socialaccount_set.all().delete()
        if not new and ("email" in self.changed_data or not self.instance.is_active):
            self.instance.set_unusable_password()  # ends every open session
        user = super().save()
        user.scopes.all().delete()
        if not user.is_superadmin:
            Scope.objects.bulk_create(
                [Scope(user=user, program=p) for p in self.cleaned_data["programs"]]
                + [Scope(user=user, faculty=f) for f in self.cleaned_data["faculties"]]
            )
        return user


@superadmin_required
def user_list(request):
    users = User.objects.prefetch_related("scopes__program", "scopes__faculty")
    return render(request, "accounts/users.html", {"users": users})


@superadmin_required
def user_edit(request, pk=None):
    user = get_object_or_404(User, pk=pk) if pk else None
    form = UserForm(request.POST or None, instance=user)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        scope = "everything" if saved.is_superadmin else ", ".join(saved.scope_labels())
        audit(request.user, "edit user" if user else "add user", saved.email, f"{saved.get_role_display()}: {scope}")
        messages.success(request, f"{saved.email} saved.")
        return redirect("user_list")
    return render(request, "accounts/user_form.html", {"form": form, "edited": user})


@require_POST
@superadmin_required
def user_delete(request, pk):
    user = get_object_or_404(User, pk=pk)
    if user == request.user:
        messages.error(request, "You cannot remove yourself.")
        return redirect("user_list")
    audit(request.user, "remove user", user.email)
    user.delete()
    messages.success(request, f"{user.email} removed.")
    return redirect("user_list")


@require_POST
@superadmin_required
def view_as(request, pk):
    user = get_object_or_404(User, pk=pk)
    request.session["view_as"] = user.pk
    audit(request.user, "view as", user.email)
    return redirect("overview")


@require_POST
def stop_view_as(request):
    request.session.pop("view_as", None)
    return redirect("user_list" if request.user.is_superadmin else "overview")


@superadmin_required
def audit_log(request):
    page = Paginator(AuditLog.objects.all(), 100).get_page(request.GET.get("page"))
    return render(request, "accounts/audit.html", {"page": page})
