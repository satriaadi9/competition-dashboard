from django.apps import AppConfig


class AccountsConfig(AppConfig):
    name = "accounts"

    def ready(self):
        from . import middleware  # noqa: F401  connects the sign-in and sign-out handlers
