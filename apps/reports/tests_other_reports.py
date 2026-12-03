"""Технические регрессии списочных отчётов (без изменения правил отбора)."""

from datetime import date
from io import BytesIO

from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import load_workbook

from apps.accounts.roles import VIEWER
from apps.accounts.testing import make_user
from apps.military.models import MilitaryRecord, ReservationDismissal
from apps.personnel.tests import make_person
from apps.references import models as ref

from .services import lists


@override_settings(MILITARY_ACCOUNT_CODES={"reserved": "R", "team": "T"})
class OtherReportsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.reserved = ref.SpecialAccountType.objects.create(name="Спец. учёт", code="R")
        cls.team = ref.SpecialAccountType.objects.create(name="Команда", code="T")
        cls.user = make_user("other-reports-viewer", VIEWER)

    def setUp(self):
        self.client.force_login(self.user)

    def download(self, slug, params=None, **kwargs):
        return self.client.get(reverse("reports:download", args=[slug]), params or {}, **kwargs)

    def test_hired_without_general_and_inclusive_period(self):
        for number, hired_on in (("101", date(2026, 1, 1)), ("102", date(2026, 1, 31)), ("103", date(2026, 2, 1))):
            MilitaryRecord.objects.create(person=make_person(number, employment_date=hired_on), special_account_type=self.reserved)
        response = self.download("hired", {"date_from": "2026-01-01", "date_to": "2026-01-31"})
        self.assertEqual(response.status_code, 200)
        book = load_workbook(BytesIO(response.content))
        self.assertEqual(book.sheetnames, ["Принятые", "Параметры отчёта"])
        self.assertEqual([row[0] for row in list(book.active.values)[1:]], ["101", "102"])
        meta = dict(book["Параметры отчёта"].values)
        self.assertEqual(meta["С"].date(), date(2026, 1, 1))
        self.assertEqual(meta["По"].date(), date(2026, 1, 31))
        self.assertTrue(meta["Дата формирования"])

    def test_vus_requires_general(self):
        response = self.download("vus", follow=True)
        self.assertContains(response, "Общий учёт: Код вида учёта не настроен.")

    @override_settings(MILITARY_ACCOUNT_CODES={"reserved": "UNKNOWN", "team": "T"})
    def test_missing_reference_blocks_download(self):
        response = self.download("hired", follow=True)
        self.assertContains(response, "Настроенный код отсутствует в справочнике.")

    @override_settings(MILITARY_ACCOUNT_CODES={"reserved": "R", "team": "R"})
    def test_duplicate_codes_block_download(self):
        response = self.download("hired", follow=True)
        self.assertContains(response, "Один код назначен нескольким видам учёта.")

    def test_inactive_reference_keeps_data_with_warning(self):
        self.reserved.is_active = False
        self.reserved.save(update_fields=["is_active"])
        MilitaryRecord.objects.create(person=make_person("101"), special_account_type=self.reserved)
        book = load_workbook(BytesIO(self.download("hired").content))
        self.assertEqual(len(list(book.active.values)), 2)
        self.assertIn("недействующая", dict(book["Параметры отчёта"].values)["Настройка: Спец. учёт"])

    def test_bad_date_has_field_error(self):
        response = self.download("hired", {"date_from": "invalid"}, follow=True)
        self.assertContains(response, "Исправьте параметры отчёта.")
        self.assertContains(response, "С:")

    def test_hired_stable_order_with_identical_names(self):
        for number, patronymic in (("101", "Борисович"), ("102", "Андреевич"), ("103", "Андреевич")):
            MilitaryRecord.objects.create(person=make_person(number, patronymic=patronymic), special_account_type=self.team)
        self.assertEqual([row[0] for row in lists.hired({})[0][2]], ["102", "103", "101"])

    def test_dismissed_diagnostics_are_read_only_and_respect_period(self):
        first = date(2026, 1, 1)
        later = date(2026, 2, 1)
        working = make_person("201")
        changed = make_person("202", dismissal_date=later)
        missing = make_person("203", dismissal_date=first)
        outside = make_person("204", dismissal_date=later)
        for person in (missing, outside):
            MilitaryRecord.objects.create(person=person, is_reserved=True, reservation_document="TEST")
        ReservationDismissal.objects.create(person=working, order="", dismissal_date=first)
        ReservationDismissal.objects.create(person=changed, order="TEST", dismissal_date=first)
        before = list(ReservationDismissal.objects.order_by("pk").values())
        records = list(MilitaryRecord.objects.order_by("pk").values())
        response = self.download("reserved-dismissed", {"date_from": "2026-01-01", "date_to": "2026-01-31"})
        self.assertEqual(response.status_code, 200)
        book = load_workbook(BytesIO(response.content))
        self.assertEqual(book.sheetnames, ["Спец. уволенные", "Диагностика", "Параметры отчёта"])
        self.assertEqual(len(list(book.active.values)), 3)
        self.assertEqual([row[1] for row in list(book["Диагностика"].values)[1:5]], [1, 1, 1, 1])
        self.assertEqual(list(ReservationDismissal.objects.order_by("pk").values()), before)
        self.assertEqual(list(MilitaryRecord.objects.order_by("pk").values()), records)
