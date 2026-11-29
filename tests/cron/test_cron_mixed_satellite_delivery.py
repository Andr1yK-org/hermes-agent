"""Cron output of a MIXED satellite (owns a bot on one platform, routed through the primary on
another): owned platforms resolve to its own bots only; routed targets on other platforms ride the
primary's bot exactly as for a credentialless satellite (#101113). Before, owning any bot made the
tick skip the routed view, so a routed Telegram DM failed "not configured/enabled"."""
from unittest.mock import MagicMock

from cron.scheduler_delivery import _resolve_target_transport
from cron.scheduler_preflight import SharedRouteAdapters
from gateway.config import Platform, PlatformConfig
from gateway.profile_routing import ProfileRoute

ROUTES = [ProfileRoute(name="dm", platform="telegram", profile="liubov", chat_id="344083191")]


def _view(own=None, owned=None):
    return SharedRouteAdapters({Platform.TELEGRAM: "PRIMARY_TG", Platform.EMAIL: "PRIMARY_EMAIL"}, ROUTES,
                               dispatch_routes=ROUTES, own=own, owned=owned)


def test_owned_platforms_never_resolve_to_the_primary():
    view = _view(own={Platform.EMAIL: "OWN_EMAIL", Platform.LOCAL: "LOCAL"}, owned={Platform.EMAIL})
    assert view.owns(Platform.EMAIL) and not view.owns(Platform.TELEGRAM) and not view.owns(Platform.LOCAL)
    assert view.get(Platform.EMAIL, {"chat_id": "x@y.z"}) == "OWN_EMAIL"
    assert view.get(Platform.TELEGRAM, {"chat_id": "344083191"}) == "PRIMARY_TG"
    assert view.get(Platform.TELEGRAM, {"chat_id": "42"}) is None
    # Its own bot on a platform is down: still its boundary, never the primary's bot there.
    down = _view(own={}, owned={Platform.EMAIL})
    assert down.get(Platform.EMAIL, {"chat_id": "x@y.z"}) is None


def test_credentialless_view_is_unchanged():
    view = _view()
    assert not view.owns(Platform.EMAIL)
    assert view.get(Platform.EMAIL, {"chat_id": "x"}) is None  # no route on email
    assert view.get(Platform.TELEGRAM, {"chat_id": "344083191"}) == "PRIMARY_TG"


def test_resolve_target_transport_uses_own_adapter_for_an_owned_platform():
    own = MagicMock(name="OWN_EMAIL")
    view = _view(own={Platform.EMAIL: own}, owned={Platform.EMAIL})
    config = MagicMock()
    config.platforms = {Platform.EMAIL: PlatformConfig(enabled=True)}
    resolved, err = _resolve_target_transport(
        {"id": "j"}, Platform.EMAIL, "email", {"platform": "email", "chat_id": "x@y.z"}, view, config)
    assert err is None and resolved[0].adapter is own

    config.platforms = {}
    resolved, err = _resolve_target_transport(
        {"id": "j"}, Platform.TELEGRAM, "telegram", {"platform": "telegram", "chat_id": "344083191"}, view, config)
    assert err is None and resolved[0].adapter == "PRIMARY_TG"
