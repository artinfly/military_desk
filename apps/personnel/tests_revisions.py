"""Регрессии: устаревшие формы не могут перезаписать или удалить актуальные данные."""

from django.contrib.auth.models import Permission
from django.db import IntegrityError
from django.test import Client, TestCase
from django.urls import reverse
from unittest.mock import patch

from apps.accounts.roles import OPERATOR, ADMIN
from apps.accounts.testing import make_user
from apps.references.models import RegistrationDocument
from apps.military.models import MilitaryRecord

from .models import Person, IdentityDocument
from .tests import make_person


class RevisionTests(TestCase):
    def setUp(self):
        self.actor = make_user("first", ADMIN)
        self.client.force_login(self.actor)
        self.second = Client()
        self.second.force_login(make_user("second", OPERATOR))
        self.person = make_person()
        self.document_type = RegistrationDocument.objects.create(name="Тестовый документ")
        self.document = IdentityDocument.objects.create(person=self.person, document_type=self.document_type, number="0001")

    def url(self, name, *args):
        return reverse(f"personnel:{name}", args=[self.person.pk, *args])

    def revision(self, url, client=None):
        page = (client or self.client).get(url)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'name="revision"')
        return page.context["revision"]

    def data(self, revision, **changes):
        return {"revision": revision, "tab_number": self.person.tab_number,
                "last_name": "Тестов", "first_name": "Тест", "gender": self.person.gender,
                "birth_date": self.person.birth_date.isoformat(), **changes}

    def test_two_users_edit_same_card(self):
        url = self.url("edit")
        first = self.revision(url)
        second = self.revision(url, self.second)
        self.assertEqual(self.client.post(url, self.data(first, phone="111")).status_code, 302)
        response = self.second.post(url, self.data(second, phone="222"))
        self.assertContains(response, "Изменения не сохранены", status_code=409)
        self.assertNotContains(response, 'type="submit">Сохранить', status_code=409)
        self.person.refresh_from_db()
        self.assertEqual(self.person.phone, "111")
        self.assertEqual(self.second.post(url, self.data(self.revision(url, self.second), phone="222")).status_code, 302)

    def test_missing_and_modified_revision_rejected(self):
        url = self.url("edit")
        for revision in ("", "0" * 64, "invalid"):
            self.assertEqual(self.client.post(url, self.data(revision)).status_code, 409)
        self.person.refresh_from_db()
        self.assertEqual(self.person.last_name, "Петров")

    def test_revision_bound_to_user_and_action(self):
        url = self.url("edit")
        token = self.revision(url)
        self.assertEqual(self.second.post(url, self.data(token)).status_code, 409)
        self.assertEqual(self.client.post(self.url("delete"), {"revision": token}).status_code, 409)
        self.assertTrue(Person.objects.filter(pk=self.person.pk).exists())

    def test_section_change_detected_even_without_person_timestamp(self):
        url = self.url("section_edit", "documents", self.document.pk)
        token = self.revision(url)
        IdentityDocument.objects.filter(pk=self.document.pk).update(number="0002")
        response = self.client.post(url, {"revision": token, "document_type": self.document_type.pk, "number": "0003"})
        self.assertEqual(response.status_code, 409)
        self.document.refresh_from_db()
        self.assertEqual(self.document.number, "0002")

    def test_singleton_created_after_form_opened(self):
        url = self.url("section_single", "military")
        token = self.revision(url)
        MilitaryRecord.objects.create(person=self.person, note="Первое сохранение")
        self.assertEqual(self.client.post(url, {"revision": token, "note": "Второе"}).status_code, 409)
        self.assertEqual(MilitaryRecord.objects.get(person=self.person).note, "Первое сохранение")

    def test_deleted_record_cannot_be_recreated_by_stale_edit(self):
        url = self.url("section_edit", "documents", self.document.pk)
        token = self.revision(url)
        self.document.delete()
        self.assertEqual(self.client.post(url, {"revision": token, "document_type": self.document_type.pk, "number": "0002"}).status_code, 409)
        self.assertFalse(IdentityDocument.objects.exists())

    def test_deleted_card_returns_conflict(self):
        url = self.url("edit")
        token = self.revision(url)
        data = self.data(token)
        self.person.delete()
        self.assertEqual(self.client.post(url, data).status_code, 409)
        self.assertFalse(Person.objects.exists())

    def test_delete_confirmation_invalidated_by_section_change(self):
        url = self.url("delete")
        token = self.revision(url)
        IdentityDocument.objects.filter(pk=self.document.pk).update(number="0002")
        self.assertEqual(self.client.post(url, {"revision": token}).status_code, 409)
        self.assertTrue(Person.objects.filter(pk=self.person.pk).exists())
        self.assertEqual(self.client.post(url, {"revision": self.revision(url)}).status_code, 302)

    def test_stale_section_delete_rejected(self):
        url = self.url("section_delete", "documents", self.document.pk)
        token = self.revision(url)
        IdentityDocument.objects.filter(pk=self.document.pk).update(number="0002")
        self.assertEqual(self.client.post(url, {"revision": token}).status_code, 409)
        self.assertTrue(IdentityDocument.objects.filter(pk=self.document.pk).exists())

    def test_permission_checked_before_lookup(self):
        user = make_user("limited")
        user.user_permissions.add(Permission.objects.get(content_type__app_label="personnel", codename="change_person"))
        self.client.force_login(user)
        for pk in (self.person.pk, 99999999):
            url = reverse("personnel:edit", args=[pk])
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url).status_code, 403)

    def test_integrity_error_does_not_break_form(self):
        url = self.url("edit")
        token = self.revision(url)
        with patch.object(Person, "save", side_effect=IntegrityError("test")):
            response = self.client.post(url, self.data(token))
        self.assertContains(response, "Не удалось сохранить данные")
        self.assertEqual(Person.objects.get(pk=self.person.pk).last_name, "Петров")
