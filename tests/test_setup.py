"""Configuration, keychain storage and the setup wizard."""

import datetime as dt
import json

import keyring
import pytest
from espn_api.requests.espn_requests import ESPNAccessDenied

from fantasy_basketball_mcp import brief_store, cli, config
from fantasy_basketball_mcp.config import Config, ConfigError
from fantasy_basketball_mcp.espn import LeagueError

SWID = "{12345678-ABCD-ABCD-ABCD-1234567890AB}"
S2 = "AEB" + "secretcookie%2B" * 10
URL = "https://fantasy.espn.com/basketball/league?leagueId=555"


class Script:
    """Answers prompts in order and fails loudly on an unexpected one."""

    def __init__(self, *answers, secrets=()):
        self.answers, self.secrets = list(answers), list(secrets)

    def prompts(self):
        return cli.Prompts(lambda _: self.answers.pop(0), lambda _: self.secrets.pop(0))


@pytest.fixture
def private_league(monkeypatch, data):
    data.league.teams[2].owners = [{"id": SWID.lower()}]

    def fetch(cfg):
        if not cfg.espn_s2:
            raise LeagueError("denied") from ESPNAccessDenied("no cookies")
        return data

    monkeypatch.setattr(cli, "fetch_league", fetch)


# --- configuration --------------------------------------------------------


def test_environment_overrides_saved_settings(monkeypatch):
    config.save(Config(league_id=1, year=2027, team_id=2, espn_s2=S2, swid=SWID))
    monkeypatch.setenv("ESPN_TEAM_ID", "9")
    loaded = config.load()
    assert (loaded.league_id, loaded.team_id, loaded.espn_s2, loaded.swid) == (1, 9, S2, SWID)


def test_cookies_never_reach_disk_or_repr():
    cfg = Config(league_id=1, year=2027, espn_s2=S2, swid=SWID)
    text = config.save(cfg).read_text() + repr(cfg)
    assert S2 not in text
    assert SWID not in text


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "No ESPN league"),
        ({"ESPN_LEAGUE_ID": "abc"}, "whole number"),
        ({"ESPN_LEAGUE_ID": "1", "ESPN_S2": "x"}, "Set both"),
        ({"ESPN_LEAGUE_ID": "1", "ESPN_CACHE_SECONDS": "soon"}, "must be a number"),
    ],
)
def test_invalid_environment(monkeypatch, env, message):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    with pytest.raises(ConfigError, match=message):
        config.load()


def test_missing_keychain_entry_points_to_setup(isolated_environment):
    config.save(Config(league_id=1, year=2027, espn_s2=S2, swid=SWID))
    isolated_environment.store.clear()
    with pytest.raises(ConfigError, match="setup"):
        config.load()


def test_corrupt_settings_file():
    path = config.config_path()
    path.parent.mkdir(parents=True)
    path.write_text("{oops")
    with pytest.raises(ConfigError, match="Could not read"):
        config.load()


def test_unusable_keychain_saves_nothing(monkeypatch):
    def broken(*_):
        raise keyring.errors.NoKeyringError

    monkeypatch.setattr(keyring, "set_password", broken)
    with pytest.raises(ConfigError, match="environment variables"):
        config.save(Config(league_id=1, year=2027, espn_s2=S2, swid=SWID))
    assert not config.config_path().exists()


def test_season_rolls_over_in_august():
    assert config.default_season(dt.date(2026, 7, 31)) == 2026
    assert config.default_season(dt.date(2026, 8, 1)) == 2027


def test_swid_braces_are_optional():
    assert config.normalize_swid(SWID.strip("{}")) == SWID
    with pytest.raises(ConfigError):
        config.normalize_swid("nope")


@pytest.mark.parametrize(
    ("pasted", "message"),
    [
        ("", "Nothing was pasted"),
        (SWID, "That is the SWID"),
        (S2[:40], "only 40 characters"),
        (S2 + "; SWID=x", "characters a cookie"),
    ],
)
def test_espn_s2_paste_mistakes_are_named(pasted, message):
    with pytest.raises(ConfigError, match=message):
        config.normalize_espn_s2(pasted)


def test_cookie_labels_and_quotes_are_tolerated():
    assert config.normalize_espn_s2(f' espn_s2="{S2}" ') == S2
    assert config.normalize_swid(f"SWID={SWID}") == SWID


def test_league_url_parsing():
    assert cli.parse_league_url(URL + "&teamId=3") == (555, 3)
    assert cli.parse_league_url(" 555 ") == (555, None)
    with pytest.raises(ConfigError):
        cli.parse_league_url("https://espn.com")


# --- wizard ---------------------------------------------------------------


def test_setup_private_league_detects_team(private_league, tmp_path, capsys):
    host = tmp_path / "claude.json"
    script = Script(URL + "&teamId=1", "y", secrets=[S2, SWID])
    cli.run_setup(script.prompts(), host)
    assert config.load().team_id == 3  # owner match beats the rival's teamId in the URL
    entry = json.loads(host.read_text())["mcpServers"]["fantasy-basketball"]
    assert "env" not in entry
    output = capsys.readouterr().out
    assert S2 not in output
    assert SWID not in output


def test_bad_pastes_are_explained_and_retried(private_league, tmp_path, capsys):
    script = Script("not a url", URL, "y", secrets=[SWID, S2, "oops", SWID])
    cli.run_setup(script.prompts(), tmp_path / "claude.json")
    output = capsys.readouterr().out
    assert "That is the SWID" in output
    assert f"Received {len(S2)} characters" in output
    assert S2 not in output
    assert config.load().espn_s2 == S2


def test_refused_login_is_retried_then_gives_up_without_saving(
    monkeypatch, tmp_path, capsys, isolated_environment
):
    def refuse(_):
        raise LeagueError("denied") from ESPNAccessDenied("no")

    monkeypatch.setattr(cli, "fetch_league", refuse)
    script = Script(URL, secrets=[S2, SWID] * cli.MAX_ATTEMPTS)
    with pytest.raises(ConfigError, match="Nothing was saved"):
        cli.run_setup(script.prompts(), tmp_path / "claude.json")
    assert "not a member of this league" in capsys.readouterr().out
    assert isolated_environment.store == {}
    assert not config.config_path().exists()


def test_setup_migrates_plaintext_login(private_league, tmp_path):
    host = tmp_path / "claude.json"
    other = {"command": "other", "env": {"KEEP": "me"}}
    mine = {
        "command": "custom",
        "args": ["x"],
        "env": {"ESPN_LEAGUE_ID": "555", "ESPN_S2": S2, "ESPN_SWID": SWID, "ESPN_CACHE_SECONDS": "5"},
    }
    host.write_text(json.dumps({"theme": "dark", "mcpServers": {"other": other, "fantasy-basketball": mine}}))
    cli.run_setup(Script("", "y", "y").prompts(), host)
    saved = json.loads(host.read_text())
    assert saved["theme"] == "dark"
    assert saved["mcpServers"]["other"] == other
    assert saved["mcpServers"]["fantasy-basketball"] == {
        **cli.launch_command(),
        "env": {"ESPN_CACHE_SECONDS": "5"},
    }
    assert config.load().espn_s2 == S2


def test_setup_public_league_never_asks_for_cookies(monkeypatch, data, tmp_path, capsys):
    monkeypatch.setattr(cli, "fetch_league", lambda _: data)
    cli.run_setup(Script(URL, "2", "n").prompts(), tmp_path / "claude.json")
    assert config.load().team_id == 2
    assert not (tmp_path / "claude.json").exists()
    assert "mcpServers" in capsys.readouterr().out


def test_setup_leaves_unreadable_host_config_alone(tmp_path):
    host = tmp_path / "claude.json"
    host.write_text("{broken")
    with pytest.raises(ConfigError, match="left it unchanged"):
        cli.run_setup(Script().prompts(), host)
    assert host.read_text() == "{broken"


def test_doctor_and_logout(private_league, capsys, isolated_environment):
    config.save(Config(league_id=555, year=2027, team_id=3, espn_s2=S2, swid=SWID))
    cli.main(["doctor"])
    output = capsys.readouterr().out
    assert "Team 3" in output
    assert S2 not in output
    brief_store.path().write_text("{}")
    cli.main(["logout"])
    assert isolated_environment.store == {}
    assert not config.config_path().exists()
    assert not brief_store.path().exists()


def test_failed_logout_is_reported_and_keeps_settings(monkeypatch):
    config.save(Config(league_id=555, year=2027, espn_s2=S2, swid=SWID))

    def locked(*_):
        raise keyring.errors.KeyringLocked

    monkeypatch.setattr(keyring, "get_password", locked)
    with pytest.raises(SystemExit, match="Could not remove"):
        cli.main(["logout"])
    assert config.config_path().exists()


def test_host_config_edits_during_setup_and_symlinks_survive(private_league, tmp_path):
    real, link = tmp_path / "real.json", tmp_path / "claude.json"
    real.write_text("{}")
    link.symlink_to(real)

    def ask(question):
        if "Update Claude Desktop" in question:
            real.write_text('{"added": "meanwhile"}')
            return "y"
        return URL

    cli.run_setup(cli.Prompts(ask, Script(secrets=[S2, SWID]).prompts().ask_secret), link)
    assert link.is_symlink()
    assert json.loads(real.read_text())["added"] == "meanwhile"


def test_declining_the_update_warns_about_plaintext_login(private_league, tmp_path, capsys):
    host = tmp_path / "claude.json"
    env = {"ESPN_LEAGUE_ID": "555", "ESPN_S2": S2, "ESPN_SWID": SWID}
    host.write_text(json.dumps({"mcpServers": {"fantasy-basketball": {"env": env}}}))
    cli.run_setup(Script("", "y", "n").prompts(), host)
    assert "still in plain text" in capsys.readouterr().out


def test_errors_exit_cleanly():
    with pytest.raises(SystemExit, match="Error: No ESPN league"):
        cli.main(["doctor"])
