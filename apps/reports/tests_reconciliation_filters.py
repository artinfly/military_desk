"""Фильтры отчёта для сверки: выборки, Excel, права доступа и валидация."""

from datetime import date
from io import BytesIO

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from apps.accounts.roles import VIEWER
from apps.accounts.testing import make_user
from apps.military.models import CommissariatRegistration, MilitaryRecord
from apps.personnel.tests import make_person
from apps.references import models as ref

from .registry import MILITARY_VIEW, REPORT_PERMISSIONS
from .services.lists import RECONCILIATION_HEADERS, reconciliation


class ReconciliationFilterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.duty = ref.MilitaryDuty.objects.create(name="Военнообязанный")
        cls.other_duty = ref.MilitaryDuty.objects.create(name="Призывник")
        cls.first = ref.MilitaryCommissariat.objects.create(name="Первый военкомат")
        cls.second = ref.MilitaryCommissariat.objects.create(name="Второй военкомат")
        cls.inactive = ref.MilitaryCommissariat.objects.create(
            name="Недействующий военкомат", is_active=False
        )
        cls.dep_a = ref.Department.objects.create(name="Первый цех", number="10")
        cls.dep_b = ref.Department.objects.create(name="Второй цех", number="20")

        def person(tab, name, department, commissariat, **kwargs):
            duty = kwargs.pop("duty", cls.duty)
            worker = make_person(tab, last_name=name, department=department, **kwargs)
            MilitaryRecord.objects.create(person=worker, duty=duty, commissariat=commissariat)
            return worker

        cls.a = person("101", "ТестовА", cls.dep_a, cls.first)
        cls.b = person("102", "ТестовБ", cls.dep_b, cls.first)
        cls.c = person("103", "ТестовВ", cls.dep_a, cls.second)
        cls.d = person("104", "ТестовГ", cls.dep_b, cls.second)
        cls.e = person("105", "ТестовД", cls.dep_a, None)
        # Текущая приписка имеет приоритет над военкоматом в основной записи.
        CommissariatRegistration.objects.create(
            person=cls.c, commissariat=cls.first, date_from=date(2025, 1, 1)
        )
        # Закрытая приписка не заменяет значение основной записи.
        CommissariatRegistration.objects.create(
            person=cls.d, commissariat=cls.first, date_from=date(2020, 1, 1),
            date_to=date(2024, 1, 1),
        )
        person("106", "ТестовЕ", cls.dep_a, cls.first, dismissal_date=date(2025, 1, 1))
        person("107", "ТестовЖ", cls.dep_a, cls.first, duty=cls.other_duty)
        cls.viewer = make_user("reconciliation-viewer", VIEWER)

    def setUp(self):
        self.client.force_login(self.viewer)
        self.url = reverse("reports:download", args=["reconciliation"])

    def names(self, **filters):
        _, headers, rows = reconciliation(filters)[0]
        self.assertEqual(headers, RECONCILIATION_HEADERS)
        return {row[0] for row in rows}

    def test_without_filters(self):
        self.assertEqual(
            self.names(),
            {p.full_name for p in (self.a, self.b, self.c, self.d, self.e)},
        )

    def test_commissariat_matches_report_value(self):
        self.assertEqual(self.names(commissariat=self.first), {
            p.full_name for p in (self.a, self.b, self.c)
        })
        self.assertEqual(self.names(commissariat=self.second), {self.d.full_name})

    def test_latest_open_registration_takes_priority(self):
        CommissariatRegistration.objects.create(
            person=self.c,
            commissariat=self.second,
            date_from=date(2026, 1, 1),
        )
        self.assertNotIn(self.c.full_name, self.names(commissariat=self.first))
        self.assertIn(self.c.full_name, self.names(commissariat=self.second))

    def test_department_and_combined_filters(self):
        self.assertEqual(self.names(department=self.dep_a), {
            p.full_name for p in (self.a, self.c, self.e)
        })
        self.assertEqual(self.names(department=self.dep_a, commissariat=self.first), {
            self.a.full_name, self.c.full_name
        })
        self.assertEqual(self.names(department=self.dep_a, commissariat=self.second), set())

    def test_existing_picker_widgets_and_excel_download(self):
        page = self.client.get(reverse("reports:list"))
        for name, slug in (("commissariat", "commissariats"), ("department", "departments")):
            self.assertContains(page, f'name="{name}"')
            self.assertContains(page, reverse("references:choices", args=[slug]))
        response = self.client.get(self.url, {
            "commissariat": self.first.pk, "department": self.dep_a.pk
        })
        self.assertEqual(response.status_code, 200)
        sheet = load_workbook(BytesIO(response.content), read_only=True).active
        rows = list(sheet.values)
        self.assertEqual(list(rows[0]), RECONCILIATION_HEADERS)
        self.assertEqual({row[0] for row in rows[1:]}, {self.a.full_name, self.c.full_name})
        self.assertTrue(all(row[16] == str(self.first) for row in rows[1:]))

    def test_invalid_filters_never_export_unfiltered_data(self):
        for params in (
            {"commissariat": "invalid"},
            {"commissariat": self.inactive.pk},
            {"department": "999999999"},
        ):
            with self.subTest(params=params):
                self.assertRedirects(
                    self.client.get(self.url, params), reverse("reports:list")
                )

    def test_report_permission_without_reference_permission(self):
        user = make_user("report-only")
        permissions = ("personnel.view_person", MILITARY_VIEW, *REPORT_PERMISSIONS["reconciliation"])
        for permission in permissions:
            app, code = permission.split(".", 1)
            user.user_permissions.add(Permission.objects.get(
                content_type__app_label=app, codename=code
            ))
        self.client.force_login(user)
        page = self.client.get(reverse("reports:list"))
        self.assertNotContains(page, 'name="commissariat"')
        self.assertNotContains(page, 'name="department"')
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertRedirects(self.client.get(self.url, {"department": self.dep_a.pk}), reverse("reports:list"))

    def test_no_report_permission(self):
        self.client.force_login(make_user("no-report-access"))
        self.assertEqual(self.client.get(self.url, {"department": self.dep_a.pk}).status_code, 403)
