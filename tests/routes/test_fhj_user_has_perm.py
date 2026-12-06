"""_user_has_perm: global + object-level + editor_list; caller scopes article+journal."""
from fair_bioheaders_janeway.routes.views import _user_has_perm

PERM = "fhj_manage_verification"

class U:
    def __init__(self, global_perms=(), object_perms=(), authed=True, editor=False):
        self.is_authenticated = authed
        self._g = set(global_perms); self._o = set(object_perms); self._editor = editor
    def has_perm(self, perm, obj=None):
        if obj is None:
            return perm in self._g
        return perm in self._o

class Obj:
    def __init__(self, editor=None): self._editor = editor
    def editor_list(self): return [self._editor] if self._editor else []

def test_global_perm_allowed_when_caller_scoped():
    u = U(global_perms={"fhj_routes.fhj_manage_verification"})
    assert _user_has_perm(u, PERM, Obj()) is True

def test_object_level_allowed():
    u = U(object_perms={"fhj_routes.fhj_manage_verification"})
    assert _user_has_perm(u, PERM, Obj()) is True

def test_editor_list_allowed():
    ed = U(); assert _user_has_perm(ed, PERM, Obj(editor=ed)) is True

def test_unauthenticated_denied():
    assert _user_has_perm(U(authed=False, global_perms={"fhj_routes.fhj_manage_verification"}), PERM, Obj()) is False

def test_no_perm_denied():
    assert _user_has_perm(U(), PERM, Obj()) is False
