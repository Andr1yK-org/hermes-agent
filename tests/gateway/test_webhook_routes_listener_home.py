"""The shared webhook listener reads ``webhook_subscriptions.json`` from ITS home, also while a
``--route-profile`` delivery is admitted under the routed profile's scope (#142889 / PR #150071).

Before, durable admission reloaded the route table from ``get_hermes_home()`` = the routed profile's
home, found no subscriptions file there, cleared the routes and failed ``route_digest`` with
``not_found``: every profile-bound delivery got a 503 (or was silently dropped when coalesced).
"""
import json

from gateway.config import PlatformConfig
from gateway.platforms.webhook import WebhookAdapter
from hermes_constants import reset_hermes_home_override, set_hermes_home_override


def test_routes_reload_from_the_listener_home_under_a_routed_profile_scope(tmp_path, monkeypatch):
    owner = tmp_path / "hermes"
    routed = owner / "profiles" / "liubov"
    routed.mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(owner))
    (owner / "webhook_subscriptions.json").write_text(json.dumps({
        "agentmail-liuba": {"profile": "liubov", "secret": "***", "prompt": "{x}", "deliver": "log"}}))

    adapter = WebhookAdapter(PlatformConfig(enabled=True, extra={"host": "127.0.0.1", "port": 0, "routes": {}}))
    adapter._reload_dynamic_routes()
    assert "agentmail-liuba" in adapter._routes

    token = set_hermes_home_override(str(routed))  # admission runs under the routed profile's scope
    try:
        adapter._dynamic_routes_stat = None  # force a re-read
        adapter._reload_dynamic_routes()
        assert "agentmail-liuba" in adapter._routes

        from gateway.platforms.webhook import _WebhookDeliveryIdentity
        from gateway.platforms.webhook_delivery import route_digest
        chat = _WebhookDeliveryIdentity.from_parts("liubov", "agentmail-liuba", "msg_1").session_chat_id
        assert route_digest(adapter, chat)
    finally:
        reset_hermes_home_override(token)
