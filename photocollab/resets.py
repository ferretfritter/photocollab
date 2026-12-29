"""Links to set a new password for those who forgot theirs, and the email that brings them.

Knowing a username or email address only starts it. The link goes to the email address of that account, or the owner is told
and passes one on, so that nobody can take over an account by its name."""
import logging
import re
import secrets
import smtplib
import ssl
import time
from email.message import EmailMessage

from . import auth, history

log = logging.getLogger(__name__)
MAILED_SECONDS, GIVEN_SECONDS = 3600, 24 * 3600  # how long links work: those sent by email, and those the owner passes on


class Mail:
    """Sends email through the mail server in the settings, if there is one."""

    def __init__(self, config):
        self.host, self.port, self.user, self.password = config.smtp_host, config.smtp_port, config.smtp_user, config.smtp_password
        self.sender, self.address = config.smtp_from or self.user, config.app_address
        if self.address and not re.fullmatch(r"https?://[^\s/?#@]+(/[^\s?#]*)?", self.address):
            raise ValueError("APP_ADDRESS has to be the address people open, such as https://photos.example.com")

    def missing(self) -> list[str]:
        """The settings that are needed before email can be sent."""
        return [name for name, there in (("SMTP_HOST", self.host), ("SMTP_FROM", "@" in self.sender), ("APP_ADDRESS", self.address)) if not there]

    def send(self, to: str, subject: str, text: str) -> None:
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = self.sender, to, subject
        message.set_content(text)
        secure = ssl.create_default_context()
        server = (smtplib.SMTP_SSL(self.host, self.port, timeout=20, context=secure) if self.port == 465
                  else smtplib.SMTP(self.host, self.port, timeout=20))
        with server:
            if self.port != 465:
                server.ehlo()
                if server.has_extn("starttls"):
                    server.starttls(context=secure)
                elif self.user:
                    raise smtplib.SMTPException("The mail server offers no encryption, so the password was not sent to it.")
            if self.user:
                server.login(self.user, self.password)
            server.send_message(message)


def make_link(con, user_id: int, seconds: int) -> str:
    """The last part of a link that sets a new password, once. The database only has a hash of it. It comes after a #,
    which browsers do not send, so that it is not in the log of a proxy."""
    token = secrets.token_urlsafe(32)
    con.execute("DELETE FROM reset_links WHERE expires_at < ?", (time.time(),))
    con.execute("INSERT INTO reset_links VALUES (?, ?, ?)", (auth.token_hash(token), user_id, time.time() + seconds))
    return f"/#reset={token}"


def link_user(con, token: str):
    """Whose link it is, if it still works."""
    return con.execute("SELECT users.* FROM reset_links JOIN users ON users.id = user_id WHERE token = ? AND expires_at > ? AND active",
                       (auth.token_hash(token), time.time())).fetchone()


def clear(con, user_id: int) -> None:
    """After a new password, older links do not work any more and nobody waits for one."""
    con.execute("DELETE FROM reset_links WHERE user_id = ?", (user_id,))
    con.execute("DELETE FROM reset_asked WHERE user_id = ?", (user_id,))


def forgot(db, mail: Mail, name: str) -> None:
    """Someone typed this username or email address. This runs after they got their answer, which is the same for any name,
    and takes as long."""
    with db.read() as con:
        found = con.execute("SELECT * FROM users WHERE active AND (username = ?1 OR email != '' AND email = ?1 COLLATE NOCASE)", (name,)).fetchall()
    for user in found:
        by_mail = bool(user["email"]) and not mail.missing()
        with db.write() as con:
            history.concerns(user_id=user["id"])
            if user["role"] != "owner" and not by_mail:
                con.execute("INSERT OR REPLACE INTO reset_asked VALUES (?, ?)", (user["id"], time.time()))
                continue
            link = mail.address.rstrip("/") + make_link(con, user["id"], MAILED_SECONDS)
        if by_mail:
            try:
                mail.send(user["email"], "Set a new PhotoCollab password", (
                    f"Someone, probably you, asked for a new password for the username {user['username']} in PhotoCollab.\n\n"
                    f"Open this link within an hour to choose one:\n{link}\n\n"
                    "If this was not you, do nothing. Your password stays as it is.\n"))
                continue
            except (OSError, ValueError, smtplib.SMTPException) as error:
                log.warning("An email to set a new password could not be sent: %s", error)
        if user["role"] == "owner":  # there is nobody to tell, but only who runs the app can read its log
            log.warning("The owner forgot their password. Within an hour, open PhotoCollab's address followed by %s", link[link.index("/#"):])
        else:
            with db.write() as con:
                con.execute("INSERT OR REPLACE INTO reset_asked VALUES (?, ?)", (user["id"], time.time()))
