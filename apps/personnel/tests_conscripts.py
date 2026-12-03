"""Регрессия: новый фильтр списка карточек и отчёта по фильтру."""

from datetime import date
from io import BytesIO

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from apps.accounts.roles import VIEWER
from apps.accounts.testing import make_user
from apps.military.models import MilitaryRecord
from apps.references import models as ref

from .services import search_people
from .tests import make_person


class ConscriptFilterTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.conscript = ref.MilitaryDuty.objects.create(name="Призывник")
        cls.liable = ref.MilitaryDuty.objects.create(name="Военнообязанный")
        cls.first = ref.Department.objects.create(name="Первый цех")
        cls.second = ref.Department.objects.create(name="Второй цех")
        for tab, duty, department, dismissal in (
            ("901", cls.conscript, cls.first, None),
            ("902", cls.conscript, cls.second, None),
            ("903", cls.liable, cls.first, None),
            ("904", cls.conscript, cls.first, date(2025, 1, 1)),
            ("905", None, cls.first, None),
        ):
            person = make_person(tab, department=department, dismissal_date=dismissal)
            if duty is not None:
                MilitaryRecord.objects.create(person=person, duty=duty)
        cls.viewer = make_user("conscript-viewer", VIEWER)
        cls.person_only = make_user("conscript-person-only")
        cls.person_only.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="personnel", codename="view_person"
            )
        )

    def found(self, **filters):
        return set(search_people(filters).values_list("tab_number", flat=True))

    def test_filter_and_employment_status(self):
        self.assertEqual(self.found(), {"901", "902", "903", "905"})
        self.assertEqual(self.found(conscripts=True), {"901", "902"})
        self.assertEqual(self.found(conscripts=True, status="dismissed"), {"904"})
        self.assertEqual(self.found(conscripts=True, status="all"), {"901", "902", "904"})

    def test_combines_with_existing_filters(self):
        self.assertEqual(self.found(conscripts=True, department=self.first), {"901"})
        self.assertEqual(self.found(conscripts=True, duty=self.liable), set())
        self.assertEqual(self.found(conscripts=True, no_military=True), set())

    def test_list_and_export_use_same_filter(self):
        self.client.force_login(self.viewer)
        params = {"conscripts": "on", "department": self.first.pk}
        response = self.client.get(reverse("personnel:list"), params)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="conscripts"')
        self.assertContains(response, "Призывники")
        self.assertTrue(response.context["form"]["conscripts"].value())
        self.assertEqual(
            {p.tab_number for p in response.context["object_list"]}, {"901"}
        )
        export = self.client.get(reverse("reports:filter"), params)
        self.assertEqual(export.status_code, 200)
        workbook = load_workbook(BytesIO(export.content))
        try:
            self.assertEqual(
                {row[0] for row in workbook.active.iter_rows(min_row=2, values_only=True)},
                {"901"},
            )
        finally:
            workbook.close()

    def test_filter_requires_military_view_permission(self):
        self.client.force_login(self.person_only)
        url = reverse("personnel:list")
        response = self.client.get(url)
        self.assertNotContains(response, 'name="conscripts"')
        response = self.client.get(url, {"conscripts": "on"})
        self.assertEqual(response.context["paginator"].count, 0)
        self.assertTrue(response.context["form"].errors)
        self.assertEqual(
            self.client.get(reverse("reports:filter"), {"conscripts": "on"}).status_code,
            403,
        )
