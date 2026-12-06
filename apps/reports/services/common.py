"""Общее для отчётов: кто считается кем, выборки людей и текст ячеек.

Условия взяты из представлений старой программы (countsview, reservesview…),
но без их ошибок: уволенные не попадают в подсчёты, внешние совместители
действительно исключаются.
"""

from datetime import date

from django.db.models import F, OuterRef, Prefetch, Q, Subquery

from apps.military.account_codes import account_code
from apps.military.models import CommissariatRegistration
from apps.personnel.models import (
    Address,
    Assignment,
    Education,
    IdentityDocument,
    Person,
)


def assignment_order():
    """Датированные приказы раньше недатированных, при равенстве — последний ID."""
    return (
        F("order_date").desc(nulls_last=True),
        F("date_from").desc(nulls_last=True),
        "-pk",
    )


# Военная обязанность (справочник «Военная обязанность»)
LIABLE = "Военнообязанный"
CONSCRIPT = "Призывник"

# Вид приказа последнего назначения у внешних совместителей — их не бронируют
EXTERNAL_PART_TIME = "по совм. внеш."
# Источник приёма, который не попадает в форму бронирования
EXCLUDED_HIRE_SOURCE = "ИК"
# Должности водителей (начало названия, без учёта регистра)
DRIVER_POSITIONS = ("Водитель автомобиля", "Тракторист")
# Школьное образование: в отчёте по призывникам берётся образование выше школьного
SCHOOL_EDUCATION = (
    "среднее общее",
    "среднее полное",
    "среднееполное",
    "основное общее",
    "неполное среднее",
    "неполноесреднее",
)

OFFICER = Q(military__rank__is_officer=True)
IS_LIABLE = Q(military__duty__name=LIABLE)
IS_CONSCRIPT = Q(military__duty__name=CONSCRIPT)


def account(role):
    code = account_code(role)
    return Q(military__special_account_type__code=code) if code else Q(pk__in=[])


def is_driver():
    condition = Q()
    for position in DRIVER_POSITIONS:
        condition |= Q(position__istartswith=position)
    return condition


def working_people():
    """Работающие (без даты увольнения)."""
    return Person.objects.filter(dismissal_date__isnull=True)


def without_external_part_timers(people):
    """Без внешних совместителей: вид приказа последнего назначения — «по совм. внеш.»."""
    last_order = Assignment.objects.filter(person=OuterRef("pk")).order_by(
        *assignment_order()
    )
    # Без назначений (NULL) — не совместитель; NULL надо оставить явно, иначе
    # сравнение с NULL в SQL отбросит строку
    return people.annotate(
        last_order_kind=Subquery(last_order.values("order_kind")[:1])
    ).filter(
        Q(last_order_kind__isnull=True)
        | ~Q(last_order_kind__istartswith=EXTERNAL_PART_TIME)
    )


REPORT_CHUNK_SIZE = 500


def iter_report_objects(queryset):
    """Не держим все объекты ORM и их связи в памяти одновременно."""
    return queryset.iterator(chunk_size=REPORT_CHUNK_SIZE)


def with_card_data(people, *, full=True, include_assignments=True):
    """Предзагрузка связанных данных для списочных отчётов."""
    people = people.select_related(
        "department",
        "military__duty",
        "military__rank",
        "military__speciality",
        "military__reserve_composition",
        "military__commissariat",
        "military__special_account_type",
        "military__document_type",
    ).prefetch_related(
        Prefetch(
            "documents",
            IdentityDocument.objects.select_related("document_type"),
        ),
        Prefetch(
            "commissariat_history",
            CommissariatRegistration.objects.select_related("commissariat"),
        ),
    )
    if not full:
        return people
    people = people.prefetch_related(
        Prefetch(
            "addresses",
            Address.objects.select_related(
                "address_type", "region", "city", "street"
            ).order_by(
                F("registration_date").desc(nulls_last=True),
                F("date_from").desc(nulls_last=True),
                "-pk",
            ),
        ),
        Prefetch(
            "education",
            Education.objects.order_by(
                F("graduation_date").desc(nulls_last=True), "-pk"
            ),
        ),
    )
    if include_assignments:
        people = people.prefetch_related(
            Prefetch("assignments", Assignment.objects.order_by(*assignment_order()))
        )
    return people


# --- Текст ячеек ---


def text(value):
    return str(value) if value else ""


def day(value):
    return value.strftime("%d.%m.%Y") if value else ""


def passport_document(person):
    """Паспорт гражданина РФ, иначе первый документ (как в прежних отчётах)."""
    documents = list(person.documents.all())
    return next(
        (d for d in documents if "паспорт гражданина" in d.document_type.name.lower()),
        documents[0] if documents else None,
    )


def passport_number(document):
    """Серия и номер без даты выдачи."""
    return f"{document.series} {document.number}".strip() if document else ""


def passport(person):
    """Паспорт: «серия номер, дата выдачи»."""
    found = passport_document(person)
    if found is None:
        return ""
    number = passport_number(found)
    return f"{number}, {day(found.issue_date)}" if found.issue_date else number


def passport_and_snils(person):
    parts = [passport(person)]
    if person.snils:
        parts.append(f"СНИЛС {person.snils}")
    return ", ".join(part for part in parts if part)


def current_registration(person):
    """Текущая приписка к военкомату: последняя без даты окончания."""
    current = [r for r in person.commissariat_history.all() if r.date_to is None]
    return max(current, key=lambda r: r.date_from or date.min, default=None)


def commissariat(person):
    """Военкомат: по текущей приписке, иначе — из воинского учёта."""
    registration = current_registration(person)
    if registration:
        return str(registration.commissariat)
    military = getattr(person, "military", None)
    return text(military and military.commissariat)


def military_document(military):
    """Документ воинского учёта: «Военный билет АВ №1234567 (01.02.2010)»."""
    if military is None or not (military.document_series or military.document_number):
        return ""
    number = f"{military.document_series} №{military.document_number}".strip()
    dated = (
        f"{number} ({day(military.document_date)})"
        if military.document_date
        else number
    )
    return f"{text(military.document_type)} {dated}".strip()


def living_address_record(person):
    """Адрес проживания, иначе первый адрес в порядке выборки отчёта."""
    addresses = list(person.addresses.all())
    return next(
        (
            a
            for a in addresses
            if a.address_type and a.address_type.name == "Проживания"
        ),
        addresses[0] if addresses else None,
    )


def living_address(person):
    """Текст выбранного адреса проживания."""
    return text(living_address_record(person))


def relatives_summary(person):
    """Состав семьи для отчётов с полным списком родственников."""
    return "; ".join(
        f"{relative}" + (f", {day(relative.birth_date)}" if relative.birth_date else "")
        for relative in person.relatives.all()
    )


def workshop(person):
    """Цех: номер (как в старых отчётах), иначе название."""
    department = person.department
    return text(department and (department.number or department.name))


def higher_education(person):
    """Последнее образование выше школьного (для призывников)."""
    return next(
        (
            e
            for e in person.education.all()
            if not any(s in e.education_type.lower() for s in SCHOOL_EDUCATION)
        ),
        None,
    )


def age(person, today):
    born = person.birth_date
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))
