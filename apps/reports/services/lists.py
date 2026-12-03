"""Списочные отчёты воинского учёта (по представлениям старой программы).

Каждый отчёт — функция params -> [(название листа, шапка, строки)]; params —
проверенные параметры формы (период). Строки собираются из выборки с
with_card_data, поэтому запросов к базе — несколько на весь отчёт.
"""

from django.db.models import Count, Exists, F, OuterRef, Prefetch, Q
from django.utils import timezone

from apps.military.models import (
    CommissariatRegistration, MilitaryRecord, ReservationDismissal,
)
from apps.personnel.models import Person, Relative

from .common import (
    EXCLUDED_HIRE_SOURCE,
    IS_CONSCRIPT,
    IS_LIABLE,
    account,
    age,
    commissariat,
    current_registration,
    day,
    higher_education,
    living_address,
    living_address_record,
    military_document,
    passport,
    passport_and_snils,
    passport_document,
    text,
    with_card_data,
    without_external_part_timers,
    working_people,
    workshop,
)


def _period(queryset, field, params):
    """Отбор по периоду «с — по» из параметров (пустые границы не ограничивают)."""
    if params.get("date_from"):
        queryset = queryset.filter(**{f"{field}__gte": params["date_from"]})
    if params.get("date_to"):
        queryset = queryset.filter(**{f"{field}__lte": params["date_to"]})
    return queryset


# --- Форма бронирования и принятые (reservesview, hiring_view) ---

CARD_HEADERS = [
    "Таб. номер",
    "ФИО",
    "Пол",
    "Дата рождения",
    "Паспорт",
    "СНИЛС",
    "ВУС",
    "Военкомат",
    "Дата постановки на учёт",
    "Состав",
    "Звание",
    "Военная обязанность",
    "Цех",
    "Должность",
    "Вид учёта",
    "Дата приёма",
    "Участник СВО",
    "Документ воинского учёта",
]


def card_row(person):
    military = getattr(person, "military", None)
    registration = current_registration(person)
    return [
        person.tab_number,
        person.full_name,
        person.get_gender_display(),
        person.birth_date,
        passport(person),
        person.snils,
        text(military and military.speciality),
        commissariat(person),
        registration.date_from if registration else None,
        text(military and military.reserve_composition),
        text(military and military.rank),
        text(military and military.duty),
        workshop(person),
        person.position,
        text(military and military.special_account_type),
        person.employment_date,
        "Да" if person.is_svo else "Нет",
        military_document(military),
    ]


def _rows(people):
    return [
        card_row(p)
        for p in with_card_data(people.order_by("last_name", "first_name", "patronymic", "pk"), full=False)
    ]


def reservation_people():
    """Работающие военнообязанные для формы бронирования (без внешних совместителей)."""
    people = (
        working_people().filter(IS_LIABLE).exclude(hire_source=EXCLUDED_HIRE_SOURCE)
    )
    return without_external_part_timers(people)


def reservation_form(params):
    """Форма бронирования и два приложения — листами одной книги.

    Приложение 1 — ВУС из перечня (флажок у ВУС), приложение 2 — люди с документом,
    отмеченным «Отдельно в приложении 2» (их нет в форме и приложении 1).
    """
    people = with_card_data(
        reservation_people().order_by("last_name", "first_name", "patronymic", "pk"), full=False
    )
    main, appendix_one, appendix_two = [], [], []
    for person in people:
        record = person.military
        row = card_row(person)
        if record.document_type and record.document_type.in_reservation_appendix:
            appendix_two.append(row)
        else:
            main.append(row)
            if record.speciality and record.speciality.in_reservation_list:
                appendix_one.append(row)
    return [
        ("Форма", CARD_HEADERS, main),
        ("Приложение 1", CARD_HEADERS, appendix_one),
        ("Приложение 2", CARD_HEADERS, appendix_two),
    ]


def hired(params):
    """Работающие с бронью или в команде, принятые за период."""
    people = working_people().filter(account("reserved") | account("team"))
    people = _period(people, "employment_date", params)
    return [("Принятые", CARD_HEADERS, _rows(people))]


# --- Спец. уволенные (dis_spec_view) ---

DISMISSED_HEADERS = [
    "ФИО",
    "Дата рождения",
    "Паспорт",
    "СНИЛС",
    "ВУС",
    "Военкомат",
    "Удостоверение / приказ",
    "Дата увольнения",
]


def _dismissed_diagnostics(items, params):
    """Только чтение: проверка сохранённых записей и возможных пропусков."""
    summary = items.aggregate(
        working=Count("pk", filter=Q(person__dismissal_date__isnull=True)),
        different_date=Count("pk", filter=Q(person__dismissal_date__isnull=False)
                             & ~Q(dismissal_date=F("person__dismissal_date"))),
        empty_order=Count("pk", filter=Q(order="")),
    )
    matching = ReservationDismissal.objects.filter(
        person_id=OuterRef("person_id"), order=OuterRef("reservation_document"),
    )
    missing = _period(
        MilitaryRecord.objects.filter(is_reserved=True, person__dismissal_date__isnull=False),
        "person__dismissal_date", params,
    ).filter(~Exists(matching)).count()
    return [
        ["Записи о сотрудниках, которые сейчас работают", summary["working"]],
        ["Записи с датой увольнения, отличной от карточки", summary["different_date"]],
        ["Записи без номера удостоверения / приказа", summary["empty_order"]],
        ["Уволенные с отметкой о бронировании без записи с тем же приказом", missing],
        ["Область проверки", "Первые три показателя — по дате сохранённой записи; последний — по текущей дате увольнения в карточке. Использованы выбранные границы периода."],
        ["Примечание", "Показатели могут пересекаться. Отчёт не изменяет данные; расхождения требуют проверки."],
    ]


def reserved_dismissed(params):
    """Уволенные забронированные (раздел «Увольнения забронированных»)."""
    items = _period(ReservationDismissal.objects.all(), "dismissal_date", params)
    items = items.order_by("-dismissal_date", "person__last_name", "person__first_name", "person__patronymic", "pk")
    people = with_card_data(
        Person.objects.filter(pk__in=items.values("person_id")), full=False
    )
    people = {p.pk: p for p in people}
    rows = []
    for item in items:
        person = people[item.person_id]
        military = getattr(person, "military", None)
        rows.append(
            [
                person.full_name,
                person.birth_date,
                passport(person),
                person.snils,
                text(military and military.speciality),
                commissariat(person),
                item.order,
                item.dismissal_date,
            ]
        )
    return [
        ("Спец. уволенные", DISMISSED_HEADERS, rows),
        ("Диагностика", ["Проверка", "Результат"], _dismissed_diagnostics(items, params)),
    ]


# --- Призывники (recruitsview) ---

CONSCRIPT_HEADERS = [
    "ФИО",
    "Место рождения",
    "Дата рождения",
    "Возраст",
    "Учебное заведение",
    "Специальность",
    "Документ об образовании",
    "Дата окончания",
    "Уровень образования",
    "Адрес проживания",
    "Дата регистрации по адресу",
    "Военкомат",
    "Отметка военкомата",
    "Должность",
    "Дата назначения",
    "Цех",
    "Паспорт и СНИЛС",
    "Код подразделения",
    "Кем выдан документ",
    "ИНН",
    "Состав семьи (родственники)",
]


def conscripts(params):
    today = timezone.localdate()
    people = with_card_data(
        working_people().filter(IS_CONSCRIPT).order_by(
            "last_name", "first_name", "patronymic", "pk"
        )
    ).prefetch_related(Prefetch("relatives", Relative.objects.select_related("relation")))
    rows = []
    for person in people:
        education = higher_education(person)
        assignment = next(iter(person.assignments.all()), None)
        address = living_address_record(person)
        document = passport_document(person)
        relatives = "; ".join(
            f"{r}" + (f", {day(r.birth_date)}" if r.birth_date else "")
            for r in person.relatives.all()
        )
        rows.append(
            [
                person.full_name,
                person.birth_place,
                person.birth_date,
                age(person, today),
                education.institution if education else "",
                education.speciality if education else "",
                (
                    f"{education.document_series} {education.document_number}".strip()
                    if education
                    else ""
                ),
                education.graduation_date if education else None,
                education.education_type if education else "",
                text(address),
                address.registration_date if address else None,
                commissariat(person),
                text(person.military.duty),
                person.position,
                assignment.date_from if assignment else None,
                workshop(person),
                passport_and_snils(person),
                document.subdivision_code if document else "",
                document.issued_by if document else "",
                person.inn,
                relatives,
            ]
        )
    return [("Призывники", CONSCRIPT_HEADERS, rows)]


# --- ВУС по видам учёта (specialscountsview) ---


def vus_by_account(params):
    """Работающие военнообязанные: по каждой ВУС — бронь, команда, общий учёт и всего."""
    rows = (
        working_people()
        .filter(IS_LIABLE, military__speciality__isnull=False)
        .values("military__speciality__name")
        .annotate(
            reserved=Count("pk", filter=account("reserved")),
            team=Count("pk", filter=account("team")),
            general=Count("pk", filter=account("general")),
            total=Count("pk"),
        )
        .order_by("military__speciality__name")
    )
    headers = ["ВУС", "Бронь", "Команда", "Общий учёт", "Всего"]
    data = [
        [
            r["military__speciality__name"],
            r["reserved"],
            r["team"],
            r["general"],
            r["total"],
        ]
        for r in rows
    ]
    if data:
        data.append(["Итого", *(sum(r[i] for r in data) for i in range(1, 5))])
    return [("ВУС по видам учёта", headers, data)]


RECONCILIATION_HEADERS = [
    "ФИО",
    "Звание",
    "Категория запаса",
    "Состав",
    "ВУС",
    "Категория годности",
    "Категория учёта",
    "Дата рождения, место",
    "Образование",
    "Серия номер",
    "Подразделение",
    "СНИЛС",
    "ИНН",
    "Место жительства",
    "Цех/Отдел",
    "Должность",
    "Военкомат",
    "Родственники",
]


def reconciliation(params):
    """Одна строка на работающего военнообязанного с учётом выбранных фильтров."""
    people = working_people().filter(IS_LIABLE)
    department = params.get("department")
    selected_commissariat = params.get("commissariat")
    if department is not None:
        people = people.filter(department=department)
    if selected_commissariat is not None:
        # Предварительный отбор в БД без размножения строк. Точное совпадение
        # проверяется ниже тем же правилом, что используется для вывода отчёта.
        matching_registration = CommissariatRegistration.objects.filter(
            person_id=OuterRef("pk"),
            date_to__isnull=True,
            commissariat=selected_commissariat,
        )
        people = people.filter(
            Q(military__commissariat=selected_commissariat)
            | Exists(matching_registration)
        )
    people = (
        with_card_data(people)
        .select_related("military__reserve_category", "military__fitness_category")
        .prefetch_related(
            Prefetch("relatives", Relative.objects.select_related("relation"))
        )
        .order_by("last_name", "first_name", "patronymic", "pk")
    )
    rows = []
    for person in people:
        military = person.military
        if selected_commissariat is not None:
            registration = current_registration(person)
            commissariat_id = (
                registration.commissariat_id
                if registration is not None
                else military.commissariat_id
            )
            if commissariat_id != selected_commissariat.pk:
                continue
        documents = list(person.documents.all())
        document = next(
            (
                d
                for d in documents
                if "паспорт гражданина" in d.document_type.name.lower()
            ),
            documents[0] if documents else None,
        )
        account_type = text(military.special_account_type)
        if military.is_reserved and military.reservation_document:
            account_type += f" ({military.reservation_document})"
        education = "; ".join(
            " — ".join(v for v in (e.education_type, e.institution, e.speciality) if v)
            for e in person.education.all()
        )
        relatives = "; ".join(
            f"{r}" + (f", {day(r.birth_date)}" if r.birth_date else "")
            for r in person.relatives.all()
        )
        rows.append(
            [
                person.full_name,
                text(military.rank),
                text(military.reserve_category),
                text(military.reserve_composition),
                text(military.speciality),
                text(military.fitness_category),
                account_type,
                ", ".join(v for v in (day(person.birth_date), person.birth_place) if v),
                education,
                f"{document.series} {document.number}".strip() if document else "",
                document.issued_by if document else "",
                person.snils,
                person.inn,
                living_address(person),
                workshop(person),
                person.position,
                commissariat(person),
                relatives,
            ]
        )
    return [("Сверка запаса", RECONCILIATION_HEADERS, rows)]


def unaccounted(params):
    """Работающие без воинских сведений либо без вида учёта и пояснения."""
    people = (
        working_people()
        .filter(
            Q(military__isnull=True)
            | (
                IS_LIABLE
                & Q(military__special_account_type__isnull=True, military__note="")
            )
        )
        .select_related("department")
        .order_by("last_name", "first_name", "patronymic", "pk")
    )
    return [
        (
            "Неучтённые",
            ["Таб. номер", "ФИО", "Дата рождения", "Место работы"],
            [
                [p.tab_number, p.full_name, p.birth_date, text(p.department)]
                for p in people
            ],
        )
    ]
