"""Данные отчётов.

«Отчёт по фильтру» — те же люди, что в списке карточек с выбранными фильтрами
(apps.personnel.services.search_people), с колонками старой программы.
"""

from django.db.models import F, Prefetch

from apps.personnel.models import Address, Education, IdentityDocument, Relative

from .common import (
    iter_report_objects,
    living_address,
    passport_document,
    passport_number,
    text,
)

# Родственники, которые считаются детьми (по названию степени родства)
CHILD_RELATIONS = ("Сын", "Дочь")

FILTER_REPORT_HEADERS = [
    "Таб. номер",
    "Фамилия имя отчество",
    "Дата рождения",
    "Воинское звание",
    "Категория запаса",
    "Состав",
    "ВУС",
    "Категория годности",
    "Место рождения",
    "Паспорт, СНИЛС",
    "Учебное заведение",
    "Место жительства",
    "Дети",
    "Должность",
    "Место работы",
    "Место приписки",
    "Примечание",
]


def with_report_data(people):
    """Добавляет к выборке всё, что нужно отчёту, — без запроса на каждого человека."""
    return people.select_related(
        "department",
        "military__rank",
        "military__reserve_category",
        "military__reserve_composition",
        "military__speciality",
        "military__fitness_category",
        "military__commissariat",
    ).prefetch_related(
        Prefetch("documents", IdentityDocument.objects.select_related("document_type")),
        Prefetch(
            "addresses",
            Address.objects.select_related("address_type", "region", "city", "street"),
        ),
        Prefetch(
            "relatives",
            Relative.objects.select_related("relation").filter(
                relation__name__in=CHILD_RELATIONS
            ),
            to_attr="children",
        ),
        Prefetch(
            "education",
            Education.objects.order_by(
                "-is_main", F("graduation_date").desc(nulls_last=True), "-pk"
            ),
        ),
    )


def _passport_and_snils(person):
    # В этом отчёте исторически не выводится дата выдачи паспорта.
    document = passport_document(person)
    parts = [passport_number(document)] if document else []
    if person.snils:
        parts.append(f"СНИЛС {person.snils}")
    return ", ".join(parts)


def _children(person):
    return ", ".join(
        (
            f"{child.first_name} {child.birth_date.year}"
            if child.birth_date
            else child.first_name
        )
        for child in person.children
    )


def filter_report_rows(people):
    """Строки «Отчёта по фильтру» для выборки карточек."""
    rows = []
    for person in iter_report_objects(with_report_data(people)):
        military = getattr(person, "military", None)
        education = next(iter(person.education.all()), None)
        rows.append(
            [
                person.tab_number,
                person.full_name,
                person.birth_date,
                text(military and military.rank),
                text(military and military.reserve_category),
                text(military and military.reserve_composition),
                text(military and military.speciality),
                text(military and military.fitness_category),
                person.birth_place,
                _passport_and_snils(person),
                text(education and education.institution),
                living_address(person),
                _children(person),
                person.position,
                text(person.department),
                text(military and military.commissariat),
                text(military and military.note),
            ]
        )
    return rows
