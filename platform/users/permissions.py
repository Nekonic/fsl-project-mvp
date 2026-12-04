from rest_framework import authentication, exceptions, permissions

from cr import errors
from users.models import PasswordChangeRequired


def must_change_password(user) -> bool:
    return bool(getattr(user, "pk", None)) and PasswordChangeRequired.objects.filter(user_id=user.pk).exists()


def refuse_until_password_changed(user, request) -> None:
    view = (getattr(request, "parser_context", None) or {}).get("view")
    if getattr(view, "before_password_change", False):
        return
    if must_change_password(user):
        raise errors.NotAPlayer(code="password_change_required")


class SessionAuthentication(authentication.SessionAuthentication):
    def authenticate(self, request):
        found = super().authenticate(request)
        if found is not None:
            refuse_until_password_changed(found[0], request)
        return found

    def enforce_csrf(self, request):
        try:
            super().enforce_csrf(request)
        except exceptions.PermissionDenied as refused:
            raise exceptions.PermissionDenied(code="csrf_failed") from refused


class CsrfChecked(permissions.BasePermission):
    def has_permission(self, request, view) -> bool:
        SessionAuthentication().enforce_csrf(request)
        return True


class IsStaff(permissions.BasePermission):
    code = "not_staff"

    def has_permission(self, request, view) -> bool:
        return bool(request.user and request.user.is_authenticated and request.user.is_staff)


class FramedSessionAuthentication(SessionAuthentication):
    def enforce_csrf(self, request):
        return None
