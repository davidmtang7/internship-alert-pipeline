import smtplib

import pytest

from internalert import mailer


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setenv("GMAIL_USER", "sender@example.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "app-password")
    monkeypatch.setenv("DIGEST_TO", "me@example.com")


class FakeSMTP:
    sent = []
    login_error = None

    def __init__(self, host, port, **options):
        assert (host, port) == ("smtp.gmail.com", 465)
        assert options["context"].check_hostname

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        if self.login_error:
            raise self.login_error
        assert (user, password) == ("sender@example.com", "app-password")

    def send_message(self, message):
        self.sent.append(message)


def test_message_has_text_and_html(monkeypatch, settings):
    monkeypatch.setattr(FakeSMTP, "sent", [])
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    mailer.send_digest("Subject", "plain", "<p>rich</p>")
    (message,) = FakeSMTP.sent
    assert message["To"] == "me@example.com"
    assert message.get_body(("plain",)).get_content().strip() == "plain"
    assert message.get_body(("html",)).get_content().strip() == "<p>rich</p>"


def test_failure_raises_without_leaking_the_account(monkeypatch, settings):
    refusal = smtplib.SMTPAuthenticationError(535, b"sender@example.com rejected")
    monkeypatch.setattr(FakeSMTP, "login_error", refusal)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    with pytest.raises(mailer.MailError) as caught:
        mailer.send_digest("Subject", "plain", "html")
    assert "sender@example.com" not in str(caught.value)


def test_missing_settings(monkeypatch, settings):
    assert mailer.missing_settings() == []
    monkeypatch.setenv("DIGEST_TO", "")
    assert mailer.missing_settings() == ["DIGEST_TO"]
