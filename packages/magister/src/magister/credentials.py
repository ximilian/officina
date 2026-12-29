"""Read tokens on the host: the environment first, then the keyring."""

from __future__ import annotations

import os

from pydantic import SecretStr

from magister import process

ACCOUNTS = ("chat", "tracker", "forge", "llm")


class CredentialError(RuntimeError):
    pass


def variable(account: str) -> str:
    if account == "llm":
        return "MAGISTER_LLM_API_KEY"
    return f"MAGISTER_{account.upper()}_TOKEN"


def token(account: str, run: process.Runner = process.run) -> SecretStr:
    """The secret for `account`; never logged, never passed to children."""
    if account not in ACCOUNTS:
        raise CredentialError(f"unknown account {account!r}")
    name = variable(account)
    value = os.environ.get(name, "").strip()
    if not value:
        try:
            done = run(
                [
                    "secret-tool",
                    "lookup",
                    "service",
                    "magister",
                    "account",
                    account,
                ]
            )
        except process.ProcessError:
            done = process.Completed(1)
        value = done.stdout.strip() if done.code == 0 else ""
    if not value:
        raise CredentialError(
            f"no {account} secret: set {name}, or run `secret-tool store "
            f"--label='magister {account}' service magister account {account}`"
        )
    if not (value.isascii() and value.isprintable()):
        raise CredentialError(f"the {account} secret has invalid characters")
    return SecretStr(value)
