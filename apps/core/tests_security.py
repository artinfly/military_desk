from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import skipUnless
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, override_settings

from .security_checks import installation_security


class InstallationSecurityTests(SimpleTestCase):
    @override_settings(ALLOWED_HOSTS=["*"], SECURE_PROXY_SSL_HEADER=("HTTP_X_FORWARDED_PROTO", "https"),
                       SESSION_COOKIE_SECURE=False, CSRF_COOKIE_SECURE=False,
                       SESSION_COOKIE_NAME="sessionid", CSRF_COOKIE_NAME="csrftoken")
    def test_detects_configuration_warnings(self):
        self.assertEqual({w.id for w in installation_security()}, {"core.W701", "core.W702", "core.W703"})

    @override_settings(ALLOWED_HOSTS=["example.test"], SECURE_PROXY_SSL_HEADER=None,
                       SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True,
                       SESSION_COOKIE_NAME="desk_session", CSRF_COOKIE_NAME="desk_csrf")
    def test_correct_configuration(self):
        self.assertEqual(installation_security(), [])

    @patch("apps.core.management.commands.backup_database.shutil.which", return_value="pg_dump")
    @patch("apps.core.management.commands.backup_database.subprocess.run")
    def test_backup_cannot_be_saved_under_static_root(self, run, which):
        with TemporaryDirectory() as directory, override_settings(STATIC_ROOT=directory):
            path = Path(directory) / "backup.dump"
            with self.assertRaises(CommandError):
                call_command("backup_database", str(path), stdout=StringIO())
            self.assertFalse(path.exists())
            run.assert_not_called()

    @skipUnless(os.name == "posix", "Проверка POSIX-прав")
    @patch("apps.core.management.commands.backup_database.shutil.which", return_value="pg_dump")
    @patch("apps.core.management.commands.backup_database.subprocess.run")
    def test_backup_permissions(self, run, which):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "backup.dump"
            def write_dump(*args, **kwargs):
                self.assertEqual(path.stat().st_mode & 0o077, 0)
                kwargs["stdout"].write(b"test")
            run.side_effect = write_dump
            call_command("backup_database", str(path), stdout=StringIO())
            self.assertEqual(path.read_bytes(), b"test")
            self.assertEqual(path.stat().st_mode & 0o077, 0)
