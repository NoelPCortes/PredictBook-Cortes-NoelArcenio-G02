import os

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction

from accounts.models import User


def required_value(name: str) -> str:
    value = os.environ.get(name)
    if not value or not value.strip():
        raise CommandError(f"Missing or empty environment variable: {name}")
    return value


class Command(BaseCommand):
    help = "Create or update the configured Traveler, Staff, and Head demo accounts."

    def handle(self, *args, **options):
        accounts = []
        seen_usernames = set()
        for role in (User.Role.TRAVELER, User.Role.STAFF, User.Role.HEAD):
            prefix = f"DEMO_{role.name}"
            username = required_value(f"{prefix}_USERNAME").strip()
            email = required_value(f"{prefix}_EMAIL").strip()
            password = required_value(f"{prefix}_PASSWORD")

            if username.casefold() in seen_usernames:
                raise CommandError(f"{prefix}_USERNAME must identify a separate account.")
            seen_usernames.add(username.casefold())
            if password.startswith("change-me"):
                raise CommandError(f"Replace the placeholder in {prefix}_PASSWORD.")
            accounts.append((role, prefix, username, email, password))

        results = []
        with transaction.atomic():
            for role, prefix, username, email, password in accounts:
                user = User.objects.select_for_update().filter(username__iexact=username).first()
                is_created = user is None
                if is_created:
                    user = User()
                if user.role == User.Role.HEAD and role != User.Role.HEAD:
                    raise CommandError(f"{prefix}_USERNAME identifies a Head and cannot be downgraded.")
                user.username = username
                user.email = email
                user.role = role
                user.promoted_by = None
                try:
                    validate_password(password, user=user)
                except ValidationError:
                    raise CommandError(f"{prefix}_PASSWORD failed Django password validation.") from None
                user.set_password(password)
                try:
                    user.save()
                except IntegrityError:
                    raise CommandError(
                        f"{prefix}_USERNAME or {prefix}_EMAIL conflicts with an existing account."
                    ) from None
                results.append((username, "created" if is_created else "updated"))

        for username, action in results:
            self.stdout.write(f"{username}: {action}")
