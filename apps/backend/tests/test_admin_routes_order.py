"""Literal /admin/users/... paths must be declared before /admin/users/{user_id}.

FastAPI matches routes in declaration order, so a literal path declared after the
parameterised one is never reached (GET /admin/users/pending was read as a user id).
"""
from app.api.v1.endpoints.admin import router


def _get_paths():
    return [r.path for r in router.routes if "GET" in getattr(r, "methods", set())]


def test_pending_users_route_is_matched_before_user_id():
    paths = _get_paths()
    assert paths.index("/users/pending") < paths.index("/users/{user_id}")


def test_no_literal_user_get_route_is_shadowed():
    paths = _get_paths()
    by_id = paths.index("/users/{user_id}")
    shadowed = [
        p for p in paths[by_id + 1:]
        if p.startswith("/users/") and p.count("/") == 2 and "{" not in p
    ]
    assert shadowed == []
