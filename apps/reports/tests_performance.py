"""Регрессии пакетной загрузки и фильтрации на изолированной тестовой базе."""

from datetime import date
from unittest.mock import patch

from django.conf import settings
from django.core.management import get_commands
from django.test import SimpleTestCase, TestCase

from apps.military.models import MilitaryRecord, ReservationDismissal
from apps.personnel.models import (
    AdditionalAttribute, Address, Assignment, Education, IdentityDocument, Person, Relative,
)
from apps.personnel.services import search_people
from apps.personnel.tests import make_person
from apps.references import models as ref

from .services import lists
from .services.filter_report import FILTER_REPORT_HEADERS, filter_report_rows

CHUNK_SETTING = "apps.reports.services.common.REPORT_CHUNK_SIZE"


class ProductionCleanupTests(SimpleTestCase):
    def test_demo_generator_is_not_registered(self):
        self.assertNotIn("apps.demo", settings.INSTALLED_APPS)
        self.assertNotIn("seed_demo", get_commands())


class ReportBatchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.department = ref.Department.objects.create(name="Тестовый цех", number="01")
        duty = ref.MilitaryDuty.objects.create(name="Военнообязанный")
        rank = ref.MilitaryRank.objects.create(name="Тестовое звание")
        passport = ref.RegistrationDocument.objects.create(name="Паспорт гражданина РФ")
        address_type = ref.AddressType.objects.create(name="Проживания")
        relation = ref.RelationType.objects.create(name="Сын")
        cls.people = []
        for n in range(5):
            person = make_person(f"TEST-{n}", department=cls.department, last_name=f"Тестов{n}")
            cls.people.append(person)
            MilitaryRecord.objects.create(person=person, duty=duty, rank=rank)
            IdentityDocument.objects.create(
                person=person, document_type=passport, series="00", number=f"000{n}",
                issue_date=date(2020, 1, 1),
            )
            Address.objects.create(person=person, address_type=address_type, house=str(n + 1))
            Relative.objects.create(person=person, relation=relation, first_name="Тест", birth_date=date(2010, 1, 1))
            Education.objects.create(person=person, institution="Тестовое учреждение", education_type="Высшее")
            Assignment.objects.create(person=person, department=cls.department)

    def test_filter_report_query_budget_and_data(self):
        # 1 основной запрос + 4 prefetch-запроса на пакет (документы,
        # адреса, дети, образование); дополнительные запросы на карточку не нужны.
        with patch(CHUNK_SETTING, 500), self.assertNumQueries(5):
            expected = filter_report_rows(Person.objects.order_by("pk"))
        with patch(CHUNK_SETTING, 2), self.assertNumQueries(13):
            actual = filter_report_rows(Person.objects.order_by("pk"))
        self.assertEqual(actual, expected)
        self.assertEqual(len(actual), 5)
        first = dict(zip(FILTER_REPORT_HEADERS, actual[0], strict=True))
        self.assertEqual(first["Паспорт, СНИЛС"], "00 0000")
        self.assertEqual(first["Дети"], "Тест 2010")
        self.assertIn("д. 1", first["Место жительства"])

    def test_reconciliation_does_not_load_assignments(self):
        # 5 связанных выборок: документы, приписка, адреса, образование,
        # родственники. История назначений в этом отчёте не используется.
        with patch(CHUNK_SETTING, 500), self.assertNumQueries(6):
            expected = lists.reconciliation({})
        with patch(CHUNK_SETTING, 2), self.assertNumQueries(16):
            actual = lists.reconciliation({})
        self.assertEqual(actual, expected)
        self.assertEqual(len(actual[0][2]), 5)

    def test_dismissed_batches_preserve_repeated_person_and_order(self):
        for index in range(5):
            ReservationDismissal.objects.create(
                person=self.people[index % 2], order=f"TEST-{index}",
                dismissal_date=date(2020, 1, index + 1),
            )
        with patch(CHUNK_SETTING, 500):
            expected = lists.reserved_dismissed({})
        with patch(CHUNK_SETTING, 2):
            actual = lists.reserved_dismissed({})
        self.assertEqual(actual, expected)
        self.assertEqual([row[-2] for row in actual[0][2]], [f"TEST-{n}" for n in range(4, -1, -1)])

    def test_attribute_filter_does_not_duplicate_cards(self):
        attribute = ref.AttributeType.objects.create(name="Тестовый атрибут")
        value = ref.AttributeValue.objects.create(name="Тестовое значение")
        for _ in range(3):
            AdditionalAttribute.objects.create(person=self.people[0], attribute=attribute, value=value)
        people = search_people({"attribute_value": value, "department": self.department})
        self.assertEqual(people.count(), 1)
        self.assertEqual(list(people.values_list("pk", flat=True)), [self.people[0].pk])
