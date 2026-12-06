import os
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from accounts.models import User


@override_settings(
    DEBUG=False,
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class SeedDemoAccountsTests(TestCase):
    def setUp(self):
        self.values = {}
        for role in User.Role:
            prefix = f"DEMO_{role.name}"
            self.values[f"{prefix}_USERNAME"] = f"demo_{role.value}"
            self.values[f"{prefix}_EMAIL"] = f"demo_{role.value}@example.test"
            self.values[f"{prefix}_PASSWORD"] = f"Fictitious fixture 34! with spacing ({role.label})"

    def seed(self, values=None, stdout=None):
        output = stdout if stdout is not None else StringIO()
        with patch.dict(os.environ, self.values if values is None else values, clear=True):
            call_command("seed_demo_accounts", stdout=output)
        return output.getvalue().splitlines()

    def test_creates_only_the_three_demo_accounts_with_hashed_passwords_in_production(self):
        unrelated = User.objects.create(username="unrelated", email="unrelated@example.test")
        self.assertEqual(
            self.seed(),
            ["demo_traveler: created", "demo_staff: created", "demo_head: created"],
        )
        for role in User.Role:
            with self.subTest(role=role):
                prefix = f"DEMO_{role.name}"
                user = User.objects.get(username=self.values[f"{prefix}_USERNAME"])
                self.assertEqual(user.role, role)
                self.assertEqual(user.email, self.values[f"{prefix}_EMAIL"])
                self.assertIsNone(user.promoted_by)
                password = self.values[f"{prefix}_PASSWORD"]
                self.assertNotEqual(user.password, password)
                self.assertTrue(user.check_password(password))
        unrelated.refresh_from_db()
        self.assertEqual(unrelated.email, "unrelated@example.test")
        self.assertEqual(User.objects.count(), 4)

    def test_rerun_updates_same_rows_and_clears_the_demo_heads_promoter(self):
        self.seed()
        promoter = User.objects.create(username="promoter", email="promoter@example.test", role=User.Role.HEAD)
        head = User.objects.get(role=User.Role.HEAD, username="demo_head")
        head.promoted_by = promoter
        head.save(update_fields=["promoted_by"])
        new_password = "Different fictional fixture 91! with spacing"
        updates = dict(self.values, DEMO_HEAD_EMAIL="replacement@example.test", DEMO_HEAD_PASSWORD=new_password)
        self.assertEqual(
            self.seed(updates),
            ["demo_traveler: updated", "demo_staff: updated", "demo_head: updated"],
        )
        head.refresh_from_db()
        self.assertEqual(head.email, "replacement@example.test")
        self.assertEqual(head.role, User.Role.HEAD)
        self.assertIsNone(head.promoted_by)
        self.assertTrue(head.check_password(new_password))
        self.assertEqual(User.objects.count(), 4)

    def test_each_missing_empty_or_blank_variable_is_named_without_partial_writes(self):
        for name in self.values:
            for invalid_value in (None, "", "   "):
                with self.subTest(name=name, invalid_value=invalid_value):
                    values = self.values.copy()
                    if invalid_value is None:
                        del values[name]
                    else:
                        values[name] = invalid_value
                    with self.assertNumQueries(0), self.assertRaisesRegex(CommandError, name):
                        self.seed(values)
                    self.assertFalse(User.objects.exists())

    def test_rejects_placeholder_and_invalid_passwords_without_printing_them(self):
        for password in ("change-me-example-with-enough-characters-27!", "12345678", "demo_head"):
            with self.subTest(password_rule=password.startswith("change-me")):
                values = dict(self.values, DEMO_HEAD_PASSWORD=password)
                output = StringIO()
                with self.assertRaisesMessage(CommandError, "DEMO_HEAD_PASSWORD") as error:
                    self.seed(values, stdout=output)
                self.assertNotIn(password, str(error.exception))
                self.assertEqual(output.getvalue(), "")
                self.assertFalse(User.objects.exists())

    def test_refuses_to_downgrade_a_head_to_traveler_or_staff(self):
        for role in (User.Role.TRAVELER, User.Role.STAFF):
            with self.subTest(role=role):
                prefix = f"DEMO_{role.name}"
                user = User.objects.create(
                    username=self.values[f"{prefix}_USERNAME"], email="existing@example.test", role=User.Role.HEAD,
                )
                with self.assertRaisesMessage(CommandError, f"{prefix}_USERNAME identifies a Head"):
                    self.seed()
                user.refresh_from_db()
                self.assertEqual(user.role, User.Role.HEAD)
                self.assertEqual(user.email, "existing@example.test")
                self.assertEqual(User.objects.count(), 1)
                user.delete()

    def test_refuses_an_email_owned_by_another_account(self):
        unrelated = User.objects.create(username="unrelated", email=self.values["DEMO_HEAD_EMAIL"].upper())
        with self.assertRaisesMessage(CommandError, "DEMO_HEAD_EMAIL"):
            self.seed()
        unrelated.refresh_from_db()
        self.assertEqual(unrelated.role, User.Role.TRAVELER)
        self.assertEqual(unrelated.username, "unrelated")
        self.assertEqual(User.objects.count(), 1)

    def test_refuses_to_use_one_username_for_multiple_roles(self):
        values = dict(self.values, DEMO_HEAD_USERNAME=self.values["DEMO_STAFF_USERNAME"].upper())
        with self.assertRaisesMessage(CommandError, "DEMO_HEAD_USERNAME must identify a separate account"):
            self.seed(values)
        self.assertFalse(User.objects.exists())
