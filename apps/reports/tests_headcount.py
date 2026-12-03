"""Регрессии отчёта «Численность»: настройки, неизменность формул, Excel и БК."""

from datetime import date, timedelta
from io import BytesIO

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from apps.accounts.roles import VIEWER
from apps.accounts.testing import make_user
from apps.legacy.hr_source import BK_COUNT_LABEL
from apps.legacy.models import ImportBatch
from apps.military.models import MilitaryRecord
from apps.personnel.tests import make_person
from apps.references import models as ref

from .services import counts


@override_settings(MILITARY_ACCOUNT_CODES={"reserved": "TEST-R", "team": "TEST-T", "general": "TEST-G"})
class HeadcountTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.reserved = ref.SpecialAccountType.objects.create(name="Спец. учёт", code="TEST-R")
        cls.team = ref.SpecialAccountType.objects.create(name="Команда", code="TEST-T")
        cls.general = ref.SpecialAccountType.objects.create(name="Общий учёт", code="TEST-G")
        cls.liable = ref.MilitaryDuty.objects.create(name="Военнообязанный")
        cls.conscript = ref.MilitaryDuty.objects.create(name="Призывник")
        cls.officer = ref.MilitaryRank.objects.create(name="Лейтенант", is_officer=True)

    def figures(self):
        return {f.title: f for f in counts.figures()}

    def test_valid_configuration_zero_is_not_missing(self):
        figures = self.figures()
        self.assertEqual(figures["Забронировано"].value, 0)
        self.assertEqual(figures["Команда"].value, 0)
        self.assertFalse(figures["Команда"].warning)

    @override_settings(MILITARY_ACCOUNT_CODES={"reserved": "NOT-FOUND", "team": "TEST-T"})
    def test_missing_and_unknown_codes(self):
        make_person("1001")
        figures = self.figures()
        self.assertIsNone(figures["Забронировано"].value)
        self.assertEqual(figures["Забронировано"].details, [("офицеров", None)])
        self.assertIn("отсутствует", figures["Забронировано"].warning)
        self.assertEqual(figures["Команда"].value, 0)
        self.assertEqual(figures["Работающих"].value, 1)
        self.assertFalse(counts.account_statuses()["general"].available)

    @override_settings(MILITARY_ACCOUNT_CODES={"reserved": "TEST-R", "team": "TEST-R", "general": "TEST-G"})
    def test_duplicate_codes_are_unavailable(self):
        figures = self.figures()
        for title in ("Забронировано", "Команда"):
            self.assertIsNone(figures[title].value)
            self.assertIn("нескольким", figures[title].warning)

    def test_inactive_reference_keeps_existing_count_with_warning(self):
        self.reserved.is_active = False
        self.reserved.save(update_fields=["is_active"])
        MilitaryRecord.objects.create(person=make_person("1001"), duty=self.liable, special_account_type=self.reserved)
        figure = self.figures()["Забронировано"]
        self.assertEqual(figure.value, 1)
        self.assertIn("недействующая", figure.warning)

    def test_existing_formulas_are_unchanged(self):
        MilitaryRecord.objects.create(person=make_person("1001"), duty=self.liable, rank=self.officer, special_account_type=self.team)
        MilitaryRecord.objects.create(person=make_person("1002"), duty=self.conscript, rank=self.officer, special_account_type=self.reserved)
        MilitaryRecord.objects.create(person=make_person("1003"), duty=self.conscript)
        MilitaryRecord.objects.create(person=make_person("1004", dismissal_date=date(2025, 1, 1)), duty=self.liable, rank=self.officer)
        c = counts.headcount()
        self.assertEqual((c["total"], c["liable"], c["officers"], c["liable_officers"]), (3, 1, 2, 1))
        self.assertEqual((c["reserved"], c["reserved_officers"], c["team"], c["team_officers"], c["conscripts"]), (1, 0, 1, 1, 1))

    def test_bk_last_value_and_date_including_zero(self):
        old = ImportBatch.objects.create(kind="hr", checksum="a" * 64, counts={BK_COUNT_LABEL: 0})
        old_time = timezone.now() - timedelta(days=2)
        ImportBatch.objects.filter(pk=old.pk).update(created_at=old_time)
        ImportBatch.objects.create(kind="hr_zip", checksum="b" * 64, counts={})
        sheets = counts.report_sheets({})
        self.assertEqual(dict(sheets[0][2])[BK_COUNT_LABEL], 0)
        self.assertEqual(dict(sheets[1][2])["Дата загрузки значения БК"], counts._date_time(old_time))
        self.assertTrue(dict(sheets[1][2])["Дата формирования"])

    def test_workbook_format_and_missing_bk(self):
        self.client.force_login(make_user("headcount-viewer", VIEWER))
        response = self.client.get(reverse("reports:download", args=["headcount"]))
        self.assertEqual(response.status_code, 200)
        book = load_workbook(BytesIO(response.content))
        self.assertEqual(book.sheetnames, ["Численность", "Методика расчёта"])
        sheet = book.active
        self.assertEqual(tuple(cell.value for cell in sheet[1]), ("Показатель", "Количество"))
        self.assertIsNone(dict(sheet.values)[BK_COUNT_LABEL])
        self.assertTrue(sheet["A2"].font.bold)
        self.assertEqual(sheet.freeze_panes, "A2")
        self.assertEqual(dict(book["Методика расчёта"].values)["Дата загрузки значения БК"], "Нет сохранённого значения")
        self.assertContains(self.client.get("/"), "с методикой расчёта")

    @override_settings(MILITARY_ACCOUNT_CODES={})
    def test_home_and_excel_show_unavailable(self):
        self.client.force_login(make_user("headcount-no-config", VIEWER))
        self.assertContains(self.client.get("/"), "Код вида учёта не настроен.")
        response = self.client.get(reverse("reports:download", args=["headcount"]))
        book = load_workbook(BytesIO(response.content))
        self.assertIsNone(dict(book.active.values)["Забронировано"])
        self.assertEqual(dict(book["Методика расчёта"].values)["Настройка: Спец. учёт"], "Код вида учёта не настроен.")
