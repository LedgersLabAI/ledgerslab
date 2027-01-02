import base64
import json

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding

from runtime.github_app import AppAuthError, GitHubApp, app_jwt, verify_readonly
from tests.fake_github import KEY, PEM, TOKEN, FakeGitHub

APP_ID = "987654"


def _unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def test_jwt_is_valid_rs256_with_short_expiry():
    token = app_jwt(APP_ID, PEM, now=1_000_000)
    header, claims, sig = token.split(".")
    KEY.public_key().verify(_unb64(sig), f"{header}.{claims}".encode(), padding.PKCS1v15(),
                            hashes.SHA256())
    c = json.loads(_unb64(claims))
    assert c["iss"] == APP_ID and c["iat"] == 999_940 and c["exp"] - c["iat"] <= 600


def test_missing_configuration_fails_closed():
    with pytest.raises(AppAuthError, match="App ID"):
        GitHubApp("", PEM)
    with pytest.raises(AppAuthError, match="private key"):
        GitHubApp(APP_ID, "")


def test_verification_succeeds_read_only_and_report_is_safe():
    gh = FakeGitHub()
    report, client = verify_readonly(GitHubApp(APP_ID, PEM, transport=gh), "424242")
    assert report.read_only_verified, report
    assert report.installation_matches_config is True
    assert set(report.token_permission_levels.values()) == {"read"}
    text = json.dumps(report.as_dict())
    for private in (APP_ID, "424242", "synthetic-org", "synthetic-repo", TOKEN):
        assert private not in text
    assert TOKEN not in repr(client)
    methods = {m for m, p, _ in gh.calls if not p.startswith("/app")}
    assert methods == {"GET"}


def test_token_request_downgrades_write_permissions_to_read():
    gh = FakeGitHub(installs=[{"id": 1, "permissions": {
        "contents": "write", "pull_requests": "write", "administration": "write",
        "metadata": "read"}}])
    report, _ = verify_readonly(GitHubApp(APP_ID, PEM, transport=gh))
    assert report.read_only_verified
    assert report.installation_write_permissions == ["administration", "contents",
                                                     "pull_requests"]
    assert "administration" not in report.token_permission_levels


def test_token_with_write_permission_is_rejected():
    gh = FakeGitHub(token_perms={"contents": "write", "metadata": "read"})
    report, client = verify_readonly(GitHubApp(APP_ID, PEM, transport=gh))
    assert not report.read_only_verified and client is None
    assert "write" in report.error


def test_installation_id_mismatch_fails():
    report, _ = verify_readonly(GitHubApp(APP_ID, PEM, transport=FakeGitHub()), "1")
    assert report.installation_matches_config is False and not report.read_only_verified


def test_multiple_installations_require_explicit_id():
    gh = FakeGitHub(installs=[{"id": 1, "permissions": {"metadata": "read"}},
                              {"id": 2, "permissions": {"metadata": "read"}}])
    report, _ = verify_readonly(GitHubApp(APP_ID, PEM, transport=gh))
    assert not report.read_only_verified and "CALIBER_INSTALLATION_ID" in report.error


def test_configured_repository_must_be_visible():
    gh = FakeGitHub()
    report, _ = verify_readonly(GitHubApp(APP_ID, PEM, transport=gh), None, "other/repo")
    assert report.target_repository_visible is False and not report.read_only_verified
    report, _ = verify_readonly(GitHubApp(APP_ID, PEM, transport=gh), None,
                                "Synthetic-Org/Synthetic-Repo")
    assert report.read_only_verified


def test_http_errors_reported_without_detail():
    def denied(method, url, headers, body, timeout):
        return 401, b'{"message": "Bad credentials"}'
    report, _ = verify_readonly(GitHubApp(APP_ID, PEM, transport=denied))
    assert not report.app_authenticated and "401" in report.error


def _variants():
    from cryptography.hazmat.primitives import serialization as ser
    pkcs1 = KEY.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.TraditionalOpenSSL,
                              ser.NoEncryption()).decode()
    body = "".join(pkcs1.strip().splitlines()[1:-1])
    return {
        "pem": pkcs1,
        "pem-escaped-newlines": pkcs1.replace("\n", "\\n"),
        "pem-reflowed": pkcs1.replace("\n", " "),
        "base64-pem": base64.b64encode(pkcs1.encode()).decode(),
        "bare-base64-body": body,
    }


@pytest.mark.parametrize("fmt", list(_variants()))
def test_private_key_accepted_in_common_secret_formats(fmt):
    from runtime.github_app import normalise_private_key
    raw = _variants()[fmt]
    pem, detected = normalise_private_key(raw)
    assert detected == fmt or (fmt == "pem-reflowed" and detected == "pem")
    app = GitHubApp(APP_ID, raw, transport=FakeGitHub())
    report, _ = verify_readonly(app)
    assert report.read_only_verified and report.private_key_format == detected


@pytest.mark.parametrize("raw,msg", [("", "not configured"), ("not a key!", "not PEM"),
                                     (base64.b64encode(b"junk").decode(), "could not be parsed")])
def test_bad_private_keys_fail_without_leaking(raw, msg):
    with pytest.raises(AppAuthError, match=msg) as exc:
        GitHubApp(APP_ID, raw)
    assert raw not in str(exc.value) or not raw


def test_our_installation_is_found_after_the_first_hundred_accounts():
    from urllib.parse import parse_qs, urlsplit
    from runtime.github_app import select_installation
    gh = FakeGitHub(installs=[{"id": n, "permissions": {"contents": "read", "metadata": "read"}} for n in range(1, 151)])
    everyone = gh.installs

    def paged(method, url, headers, body, timeout):
        query = parse_qs(urlsplit(url).query)
        size, page = int(query.get("per_page", ["30"])[0]), int(query.get("page", ["1"])[0])
        gh.installs = everyone[(page - 1) * size:page * size]
        return gh(method, url, headers, body, timeout)
    app = GitHubApp(APP_ID, PEM, transport=paged)
    assert select_installation(app, "142")["id"] == 142
    report, client = verify_readonly(app, "142")
    assert report.installations_visible == 150 and report.read_only_verified and client is not None
    with pytest.raises(AppAuthError, match="exactly one"):
        select_installation(app, None)


def test_a_list_of_installations_is_whole_or_refused():
    app, ends = GitHubApp(APP_ID, PEM, transport=None), [10_250]

    def page(method, path, auth, *rest):
        n = int(path.split("&page=")[1])
        return [{"id": i + 1} for i in range((n - 1) * 100, min(n * 100, ends[0]))]
    app._call, app._jwt = page, lambda: "signed"         # signing each page is slow, and tested above
    assert len(app.installations()) == 10_250
    ends[0] = 10_000                                     # the last page is full
    assert len(app.installations()) == 10_000
    ends[0] = 100_000                                    # as many as it reads, and not one more
    assert len(app.installations()) == 100_000
    ends[0] = 100_001
    with pytest.raises(AppAuthError, match="more installations"):
        app.installations()


def test_an_oversized_page_is_not_accepted_as_the_whole_list():
    """A page larger than the requested 100 must not push the total past 100,000."""
    app = GitHubApp(APP_ID, PEM, transport=None)

    def page(method, path, auth, *rest):
        n = int(path.split("&page=")[1])
        if n == 1000:
            return [{"id": i + 1} for i in range(99_900, 100_050)]
        if n == 1001:
            return []
        return [{"id": i + 1} for i in range((n - 1) * 100, n * 100)]
    app._call, app._jwt = page, lambda: "signed"
    with pytest.raises(AppAuthError, match="more installations"):
        app.installations()
    app._call = lambda method, path, *rest: [{"id": i + 1} for i in range(101 if path.endswith("&page=1") else 0)]
    with pytest.raises(AppAuthError, match="more installations"):      # also long before that total
        app.installations()


def test_pages_that_moved_while_they_were_read_are_not_the_whole_list():
    gh = FakeGitHub(installs=[{"id": n, "permissions": {"metadata": "read"}} for n in range(1, 101)])
    moved = lambda m, url, *rest: (200, b'[{"id": 100}]') if url.endswith("&page=2") else gh(m, url, *rest)
    report, client = verify_readonly(GitHubApp(APP_ID, PEM, transport=moved), "7")
    assert report.installations_visible is None and client is None and "changed while" in report.error


def test_an_account_that_leaves_between_two_pages_hides_nobody():
    """Number 101 moves to the first page after that was read: no number comes twice, and 101 is missing."""
    app, there, reads = GitHubApp(APP_ID, PEM, transport=None), list(range(1, 151)), []

    def page(method, path, auth, *rest):
        n = int(path.split("&page=")[1])
        found = [{"id": i} for i in there[(n - 1) * 100:n * 100]]
        reads.append(n)
        if len(reads) == 1:
            there.remove(50)
        return found
    app._call, app._jwt = page, lambda: "signed"
    with pytest.raises(AppAuthError, match="changed while"):
        app.installations()
    assert [i["id"] for i in app.installations()] == there and reads == [1, 2] * 4


@pytest.mark.parametrize("second", [b"", b"{}", b"null", b'{"message": "x"}', b'["x"]', b"[{}]",
                                    b'[{"id": null}]', b'[{"id": "7"}]', b'[{"id": 0}]', b'[{"id": true}]'])
def test_a_page_that_is_no_list_is_not_taken_as_the_last_one(second):
    gh = FakeGitHub(installs=[{"id": n, "permissions": {"metadata": "read"}} for n in range(1, 101)])
    report, client = verify_readonly(GitHubApp(APP_ID, PEM, transport=lambda m, url, *rest:
                                               (200, second) if url.endswith("&page=2") else gh(m, url, *rest)), "7")
    assert report.installations_visible is None and report.repositories_visible is None and client is None and not report.read_only_verified


def test_an_unread_list_of_installations_is_not_reported_as_none():
    def report(answer):
        gh = FakeGitHub(installs=[])
        return verify_readonly(GitHubApp(APP_ID, PEM, transport=lambda m, url, *rest: answer if "/app/installations" in url else gh(m, url, *rest)))[0]
    failed, empty = report((500, b"{}")), report((200, b"[]"))
    assert failed.app_authenticated and failed.as_dict()["installations_visible"] is None
    assert empty.as_dict()["installations_visible"] == 0
