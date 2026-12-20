from django.core.exceptions import PermissionDenied


def require(allowed):
    if not allowed:
        raise PermissionDenied
