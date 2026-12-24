"""A MIXED shared-bot satellite (owns a bot on one platform, routed through the default bot on another)
reaches its routed chats on explicit-target sends: webhook response legs and ``send_message``.

Live case: a household profile with its own email inbox (EMAIL adapter) whose Telegram DM is a
``profile_routes`` entry on the default bot. Its webhook route (``deliver: telegram``) failed every
delivery with "Platform telegram not connected": owning the email bot made ``_adapters_for_profile``
stop layering the primary's bots, and nothing else lent the shared bot for an explicit target.

The borrow stays destination-gated (#147602): only a chat a default-bot route maps to the profile,
never a platform-only lookup, never the primary on a platform the profile owns (even while its own
bot there is down).
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from gateway.authz_mixin import GatewayAuthorizationMixin
from gateway.config import GatewayConfig, Platform, PlatformConfig
from gateway.platforms.base import SendResult
from gateway.platforms.webhook import WebhookAdapter
from gateway.profile_routing import parse_profile_routes


class _Runner(GatewayAuthorizationMixin):
    def __init__(self, adapters, profile_adapters, bot_platforms, config):
        self.adapters = adapters
        self._profile_adapters = profile_adapters
        self._profile_bot_platforms = bot_platforms
        self._primary_profile_name = "default"
        self.config = config


def _target(label):
    t = MagicMock(name=label)
    t.send = AsyncMock(return_value=SendResult(success=True))
    return t


@pytest.fixture
def rig(tmp_path, monkeypatch):
    home = tmp_path / ".hermes"
    (home / "profiles" / "liubov").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setattr("hermes_cli.profiles._get_default_hermes_home", lambda: home)
    monkeypatch.setattr("hermes_cli.profiles._get_profiles_root", lambda: home / "profiles")
    config = GatewayConfig(multiplex_profiles=True)
    config.platforms = {Platform.TELEGRAM: PlatformConfig(enabled=True, extra={}),
                        Platform.DISCORD: PlatformConfig(enabled=True, extra={})}
    config.profile_routes = parse_profile_routes([
        {"name": "liubov-dm", "platform": "telegram", "chat_id": "344083191", "profile": "liubov"},
    ])
    primary_tg, primary_discord, own_email = _target("PRIMARY_TG"), _target("PRIMARY_DISCORD"), _target("OWN_EMAIL")
    runner = _Runner({Platform.TELEGRAM: primary_tg, Platform.DISCORD: primary_discord},
                     {"liubov": {Platform.EMAIL: own_email}},
                     {"liubov": {Platform.EMAIL}}, config)
    webhook = WebhookAdapter(PlatformConfig(enabled=True, extra={"host": "127.0.0.1", "port": 0, "routes": {}}))
    webhook.gateway_runner = runner
    with patch("gateway.run._multiplex_profile_homes", return_value=[("liubov", home / "profiles" / "liubov")]):
        yield runner, webhook, primary_tg, primary_discord, own_email


def test_target_adapter_lends_the_shared_bot_only_for_routed_chats(rig):
    r, _wh, primary_tg, _pd, own_email = rig
    assert r._is_shared_bot_satellite("liubov") is False  # owns a bot (email)
    assert r._is_shared_bot_satellite("liubov", Platform.TELEGRAM) is True
    assert r._target_adapter(Platform.TELEGRAM, "liubov", "344083191") == (primary_tg, False)
    # Unrouted Telegram chat, unrouted platform: no transport (caller's standalone path, as before).
    assert r._target_adapter(Platform.TELEGRAM, "liubov", "889570925") == (None, False)
    assert r._target_adapter(Platform.DISCORD, "liubov", "344083191") == (None, False)
    # Its own platform: its own bot, never the primary.
    assert r._target_adapter(Platform.EMAIL, "liubov", "x@y.z") == (own_email, False)
    # Platform-only lookups still never borrow (test_satellite_per_platform_borrow invariant).
    assert r._authorization_adapter(Platform.TELEGRAM, "liubov") is None
    assert r._adapters_for_profile("liubov") == {Platform.EMAIL: own_email}


def test_target_gate_is_per_platform_for_a_mixed_satellite(rig):
    r = rig[0]
    # Before: owning the email bot skipped the gate entirely (returned True for any Telegram chat).
    assert r._shared_bot_target_allowed(Platform.TELEGRAM, "liubov", "344083191") is True
    assert r._shared_bot_target_allowed(Platform.TELEGRAM, "liubov", "889570925") is False
    assert r._shared_bot_target_allowed(Platform.EMAIL, "liubov", "anything") is True


def test_owned_platform_whose_bot_is_down_never_borrows_the_primary(rig):
    r, _wh, primary_tg, *_ = rig
    r._profile_bot_platforms["liubov"] = {Platform.EMAIL, Platform.TELEGRAM}  # its own Telegram bot, down
    assert r._target_adapter(Platform.TELEGRAM, "liubov", "344083191") == (None, False)


@pytest.mark.asyncio
async def test_webhook_response_reaches_the_routed_dm_through_the_shared_bot(rig):
    _r, webhook, primary_tg, primary_discord, own_email = rig

    async def deliver(platform, extra):
        return await webhook._deliver_cross_platform(
            platform, "hi", {"deliver": platform, "deliver_extra": extra, "profile": "liubov"})

    res = await deliver("telegram", {"chat_id": "344083191"})
    assert res.success, res.error
    assert primary_tg.send.await_args.args[0] == "344083191"
    primary_tg.send.reset_mock()
    res = await deliver("telegram", {"chat_id": "889570925"})  # the owner's DM: not routed to liubov
    assert not res.success and "not connected" in res.error
    primary_tg.send.assert_not_awaited()
    res = await deliver("discord", {"chat_id": "1"})
    assert not res.success
    primary_discord.send.assert_not_awaited()


@pytest.mark.asyncio
async def test_pure_satellite_webhook_behaviour_is_unchanged(rig):
    r, webhook, primary_tg, *_ = rig
    r._profile_adapters["liubov"] = {}
    r._profile_bot_platforms["liubov"] = set()
    ok = await webhook._deliver_cross_platform(
        "telegram", "hi", {"deliver": "telegram", "deliver_extra": {"chat_id": "344083191"}, "profile": "liubov"})
    assert ok.success
    refused = await webhook._deliver_cross_platform(
        "telegram", "hi", {"deliver": "telegram", "deliver_extra": {"chat_id": "889570925"}, "profile": "liubov"})
    assert not refused.success and "not routed" in refused.error


def test_send_message_live_adapter_uses_the_destination_gate(rig):
    from gateway.outbound.senders import _live_adapter

    r, _wh, primary_tg, *_ = rig
    with patch("gateway.run._gateway_runner_ref", return_value=r), \
            patch("hermes_cli.profiles.get_active_profile_name", return_value="liubov"):
        assert _live_adapter(Platform.TELEGRAM, "344083191") == (r, primary_tg)
        assert _live_adapter(Platform.TELEGRAM, "889570925") == (r, None)
        assert _live_adapter(Platform.TELEGRAM) == (r, None)  # no target: platform-only, never borrows
