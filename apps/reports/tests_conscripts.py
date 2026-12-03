"""Регрессия: дополнительные колонки отчёта «Призывники» и права доступа."""

from datetime import date
from io import BytesIO

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from apps.accounts.roles import VIEWER
from apps.accounts.testing import make_user
from apps.military.models import MilitaryRecord
from apps.personnel.models import Address, IdentityDocument, Relative
from apps.personnel.tests import make_person
from apps.references import models as ref

from .registry import get_report
from .services import lists


class ConscriptReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.duty = ref.MilitaryDuty.objects.create(name="Призывник")
        cls.person = make_person("TEST-1", inn="001234567890")
        MilitaryRecord.objects.create(person=cls.person, duty=cls.duty)
        cls.url = reverse("reports:download", args=["conscripts"])

    def test_details_use_same_document_and_address_as_existing_columns(self):
        residence = ref.AddressType.objects.create(name="Проживания")
        registration = ref.AddressType.objects.create(name="Регистрации")
        Address.objects.create(
            person=self.person, address_type=registration, postal_code="000002",
            registration_date=date(2025, 2, 1),
        )
        Address.objects.create(
            person=self.person, address_type=residence, postal_code="000001",
            registration_date=date(2024, 1, 2),
        )
        passport = ref.RegistrationDocument.objects.create(name="Паспорт гражданина РФ")
        other = ref.RegistrationDocument.objects.create(name="Другой документ")
        IdentityDocument.objects.create(
            person=self.person, document_type=other, number="222",
            issue_date=date(2025, 1, 1), subdivision_code="222-222",
            issued_by="Другой орган",
        )
        IdentityDocument.objects.create(
            person=self.person, document_type=passport, series="00 01", number="000001",
            issue_date=date(2024, 1, 1), subdivision_code="001-002",
            issued_by="Тестовый орган",
        )
        son = ref.RelationType.objects.create(name="Сын")
        Relative.objects.create(
            person=self.person, relation=son, last_name="Тестов",
            first_name="Пример", birth_date=date(2020, 3, 4),
        )
        self.client.force_login(make_user("conscript-viewer", VIEWER))
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        sheet = load_workbook(BytesIO(response.content)).active
        rows = list(sheet.values)
        self.assertEqual(len(rows), 2)
        row = dict(zip(rows[0], rows[1], strict=True))
        self.assertEqual(row["Адрес проживания"], "000001")
        self.assertEqual(row["Дата регистрации по адресу"].date(), date(2024, 1, 2))
        self.assertIn("00 01 000001", row["Паспорт и СНИЛС"])
        self.assertEqual(row["Код подразделения"], "001-002")
        self.assertEqual(row["Кем выдан документ"], "Тестовый орган")
        self.assertEqual(row["ИНН"], "001234567890")
        self.assertEqual(row["Состав семьи (родственники)"], "Сын: Тестов Пример, 04.03.2020")

    def test_missing_optional_data_and_existing_report_selection(self):
        dismissed = make_person("TEST-2", dismissal_date=date(2025, 1, 1))
        MilitaryRecord.objects.create(person=dismissed, duty=self.duty)
        make_person("TEST-3")
        _, headers, rows = lists.conscripts({})[0]
        self.assertEqual(len(rows), 1)
        row = dict(zip(headers, rows[0], strict=True))
        self.assertEqual(row["Адрес проживания"], "")
        self.assertIsNone(row["Дата регистрации по адресу"])
        for field in ("Код подразделения", "Кем выдан документ", "Состав семьи (родственники)"):
            self.assertEqual(row[field], "")

    def test_report_requires_permission_to_view_relatives(self):
        user = make_user("limited-conscript-viewer")
        for app, codename in (
            ("personnel", "view_person"),
            ("military", "view_militaryrecord"),
            ("personnel", "view_identitydocument"),
            ("military", "view_commissariatregistration"),
            ("personnel", "view_address"),
            ("personnel", "view_education"),
            ("personnel", "view_assignment"),
        ):
            user.user_permissions.add(Permission.objects.get(
                content_type__app_label=app, codename=codename,
            ))
        self.assertFalse(get_report("conscripts").is_allowed(user))
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        user.user_permissions.add(Permission.objects.get(
            content_type__app_label="personnel", codename="view_relative",
        ))
        self.assertEqual(self.client.get(self.url).status_code, 200)
