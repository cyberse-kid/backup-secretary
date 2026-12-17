# core/permissions.py
from rest_framework.permissions import BasePermission


class IsStaffUser(BasePermission):
    """Solo administradores. Mira el usuario en BD, no el claim del token."""
    message = 'Solo para administradores.'

    def has_permission(self, request, view):
        return bool(request.user and request.user.is_authenticated and request.user.is_staff)
