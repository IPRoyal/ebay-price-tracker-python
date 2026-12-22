"""The datacenter proxy list: formats, credentials, PROXY_URL."""

import pytest

from proxy_config import (
    ProxyConfigError,
    parse_proxy_entry,
    parse_proxy_list,
    proxies_from_env,
    proxy_label,
    redact,
)

WANT = "http://user:pass@203.0.113.10:12323"


@pytest.mark.parametrize(
    "entry",
    [
        "203.0.113.10:12323:user:pass",
        "user:pass:203.0.113.10:12323",
        "user:pass@203.0.113.10:12323",
        "http://user:pass@203.0.113.10:12323",
    ],
)
def test_every_dashboard_format_gives_the_same_url(entry):
    assert parse_proxy_entry(entry) == WANT


def test_host_port_without_credentials_is_for_a_whitelisted_ip():
    assert parse_proxy_entry("203.0.113.10:12323") == "http://203.0.113.10:12323"


def test_host_port_takes_the_shared_username_and_password():
    assert parse_proxy_entry("203.0.113.10:12323", username="user", password="pass") == WANT


def test_entry_credentials_win_over_the_shared_ones():
    url = parse_proxy_entry("203.0.113.10:12323:own:secret", username="user", password="pass")
    assert url == "http://own:secret@203.0.113.10:12323"


def test_password_with_a_colon_and_special_characters():
    url = parse_proxy_entry("203.0.113.10:12323:user:pa:ss@1")
    assert url == "http://user:pa%3Ass%401@203.0.113.10:12323"


def test_socks5_scheme_for_the_socks5_list():
    proxies = parse_proxy_list("203.0.113.10:12324:user:pass", scheme="socks5")
    assert proxies == ["socks5://user:pass@203.0.113.10:12324"]


def test_list_with_comments_commas_blank_lines_and_duplicates():
    text = """
    # my order
    203.0.113.10:12323:user:pass, 203.0.113.11:12323:user:pass

    203.0.113.10:12323:user:pass
    """
    assert parse_proxy_list(text) == [WANT, "http://user:pass@203.0.113.11:12323"]


@pytest.mark.parametrize("entry", ["203.0.113.10", "203.0.113.10:notaport", "a:b:c", "ftp://203.0.113.10:21"])
def test_unreadable_entries_raise(entry):
    with pytest.raises(ProxyConfigError):
        parse_proxy_entry(entry)


def test_error_messages_hide_the_password():
    with pytest.raises(ProxyConfigError) as error:
        parse_proxy_entry("203.0.113.10:99999:user:topsecret")
    assert "topsecret" not in str(error.value)


def test_proxy_url_overrides_everything():
    env = {"PROXY_URL": "http://u:p@proxy.example.com:8080", "IPROYAL_DATACENTER_PROXIES": "203.0.113.10:12323"}
    assert proxies_from_env(env) == ["http://u:p@proxy.example.com:8080"]


def test_comma_separated_list_from_env_with_shared_credentials():
    env = {
        "IPROYAL_DATACENTER_PROXIES": "203.0.113.10:12323,203.0.113.11:12323",
        "IPROYAL_USERNAME": "user",
        "IPROYAL_PASSWORD": "pass",
    }
    assert proxies_from_env(env) == [WANT, "http://user:pass@203.0.113.11:12323"]


def test_list_file_from_env(tmp_path):
    path = tmp_path / "proxies.txt"
    path.write_text("203.0.113.10:12323:user:pass\n203.0.113.11:12323:user:pass\n", encoding="utf-8")
    assert len(proxies_from_env({"IPROYAL_DATACENTER_PROXIES": str(path)})) == 2


def test_missing_list_file_explains_what_to_do(tmp_path):
    with pytest.raises(ProxyConfigError, match="proxies.example.txt"):
        proxies_from_env({"IPROYAL_DATACENTER_PROXIES": str(tmp_path / "proxies.txt")})


def test_default_is_proxies_txt_in_the_current_folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ProxyConfigError, match="proxies.txt"):
        proxies_from_env({})
    (tmp_path / "proxies.txt").write_text("203.0.113.10:12323:user:pass\n", encoding="utf-8")
    assert proxies_from_env({}) == [WANT]


def test_empty_list_file_raises(tmp_path):
    path = tmp_path / "proxies.txt"
    path.write_text("# nothing yet\n", encoding="utf-8")
    with pytest.raises(ProxyConfigError, match="empty"):
        proxies_from_env({"IPROYAL_DATACENTER_PROXIES": str(path)})


def test_example_file_parses(tmp_path):
    import os

    example = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "proxies.example.txt")
    proxies = proxies_from_env({"IPROYAL_DATACENTER_PROXIES": example})
    assert len(proxies) == 3
    assert all("203.0.113." in p for p in proxies)


def test_redact_and_label():
    assert redact(WANT) == "http://user:***@203.0.113.10:12323"
    assert redact("http://203.0.113.10:12323") == "http://203.0.113.10:12323"
    assert proxy_label(WANT) == "203.0.113.10:12323"
