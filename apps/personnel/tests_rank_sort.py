"""Сортировка званий с одинаковым порядком и без звания."""

from io import BytesIO

from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from apps.accounts.roles import VIEWER
from apps.accounts.testing import make_user
from apps.military.models import MilitaryRecord
from apps.references.models import MilitaryRank

from .services import search_people, sort_people
from .tests import make_person


class RankSortTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        ranks = [
            MilitaryRank.objects.create(name="Майор", sort_order=0),
            MilitaryRank.objects.create(name="Рядовой", sort_order=0),
            MilitaryRank.objects.create(name="Капитан", sort_order=1),
        ]
        for tab, name, rank in zip(("801", "802", "803"), ("Яковлев", "Андреев", "Борисов"), ranks):
            MilitaryRecord.objects.create(person=make_person(tab, last_name=name), rank=rank)
        MilitaryRecord.objects.create(person=make_person("804"))
        make_person("805")

    def test_sort_order_then_name_and_nulls_last(self):
        for sort, expected in (("rank", ["801", "802", "803"]), ("-rank", ["803", "802", "801"])):
            with self.subTest(sort=sort):
                people, actual = sort_people(search_people({}), sort)
                numbers = list(people.values_list("tab_number", flat=True))
                self.assertEqual(actual, sort)
                self.assertEqual(numbers[:3], expected)
                self.assertEqual(set(numbers[3:]), {"804", "805"})

    def test_list_and_excel_use_same_sort(self):
        self.client.force_login(make_user("rank-viewer", VIEWER))
        for sort in ("rank", "-rank"):
            with self.subTest(sort=sort):
                params = {"sort": sort}
                page = self.client.get(reverse("personnel:list"), params)
                self.assertEqual(page.status_code, 200)
                self.assertContains(page, 'sort=' + ("-rank" if sort == "rank" else "rank"))
                response = self.client.get(reverse("reports:filter"), params)
                self.assertEqual(response.status_code, 200)
                with BytesIO(response.content) as stream:
                    book = load_workbook(stream, read_only=True)
                    try:
                        numbers = [row[0] for row in book.active.iter_rows(min_row=2, values_only=True)]
                    finally:
                        book.close()
                self.assertEqual(numbers, [p.tab_number for p in page.context["object_list"]])
