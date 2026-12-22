import importlib
import sys

import pytest
from django.core.exceptions import ImproperlyConfigured

from training.round import due, notices


@pytest.mark.parametrize("debug,key,serves", [(False, "given", True), (True, "", True), (False, "", False)])
def test_the_platform_serves_and_starts_its_timers_and_notices_unless_its_session_key_is_missing(
        monkeypatch, settings, debug, key, serves):
    settings.DEBUG = debug
    monkeypatch.setenv("DJANGO_SECRET_KEY", key)
    monkeypatch.delitem(sys.modules, "cr.wsgi", raising=False)
    started = []
    monkeypatch.setattr(due, "start", lambda: started.append("timers"))
    monkeypatch.setattr(notices, "hear", lambda: started.append("notices"))

    if serves:
        assert callable(importlib.import_module("cr.wsgi").application)
        assert started == ["timers", "notices"]
    else:
        with pytest.raises(ImproperlyConfigured, match="DJANGO_SECRET_KEY"):
            importlib.import_module("cr.wsgi")
        assert started == []
    monkeypatch.delitem(sys.modules, "cr.wsgi", raising=False)
