"""Поиск учётных карточек по фильтрам (для списка и отчёта по фильтру).

Модели personnel не зависят от military; поиск же показывает и воинские поля,
поэтому обращается к ним по связи person.military (MilitaryRecord).
"""

from django.db.models import Exists, F, OuterRef, Q

from .models import AdditionalAttribute, Person

# Колонка списка -> поле для сортировки (ключ приходит из адреса ?sort=…)
SORT_FIELDS = {
    "tab_number": "tab_number",
    "name": "last_name",
    "rank": "military__rank__sort_order",
    "birth_date": "birth_date",
    "dismissal_date": "dismissal_date",
    "duty": "military__duty__sort_order",
    "department": "department__number",
}
DEFAULT_SORT = "name"


def people_queryset():
    """Карточки со всем, что показывает список, одним запросом."""
    return Person.objects.select_related(
        "department",
        "military__rank",
        "military__duty",
        "military__special_account_type",
    )


def search_people(filters, queryset=None):
    """Карточки, подходящие под фильтры (cleaned_data формы PersonFilterForm)."""
    people = people_queryset() if queryset is None else queryset

    query = (filters.get("q") or "").strip()
    if query:
        # Табельный номер целиком или все слова запроса в ФИО («петров ив»)
        words = Q()
        for word in query.split():
            words &= (
                Q(last_name__icontains=word)
                | Q(first_name__icontains=word)
                | Q(patronymic__icontains=word)
            )
        people = people.filter(Q(tab_number=query) | words)

    status = filters.get("status") or "working"
    if status == "working":
        people = people.filter(dismissal_date__isnull=True)
    elif status == "dismissed":
        people = people.filter(dismissal_date__isnull=False)

    exact = {
        "duty": "military__duty",
        "account_type": "military__special_account_type",
    }
    for key, lookup in exact.items():
        if filters.get(key):
            people = people.filter(**{lookup: filters[key]})

    if filters.get("department"):
        people = people.filter(department=filters["department"])
    if filters.get("commissariat"):
        people = people.filter(military__commissariat=filters["commissariat"])
    if filters.get("attribute_value"):
        # EXISTS не размножает карточки при нескольких одинаковых атрибутах.
        matching = AdditionalAttribute.objects.filter(
            person_id=OuterRef("pk"), value=filters["attribute_value"]
        )
        people = people.filter(Exists(matching))

    speciality = filters.get("speciality")
    if isinstance(speciality, str):
        if speciality := speciality.strip():
            people = people.filter(military__speciality__name__icontains=speciality)
    elif speciality:
        people = people.filter(military__speciality=speciality)

    if filters.get("officers"):
        people = people.filter(military__rank__is_officer=True)
    if filters.get("reserved"):
        people = people.filter(military__is_reserved=True)
    if filters.get("conscripts"):
        # То же значение справочника, что в отчёте «Призывники».
        people = people.filter(military__duty__name="Призывник")
    if filters.get("svo"):
        people = people.filter(is_svo=True)
    if filters.get("no_military"):
        people = people.filter(military__isnull=True)

    return people


def sort_people(people, sort):
    """Сортировка по колонке: «name» — по возрастанию, «-name» — по убыванию."""
    sort = sort or DEFAULT_SORT
    key = sort.removeprefix("-")
    if key not in SORT_FIELDS:
        key, sort = DEFAULT_SORT, DEFAULT_SORT
    field = SORT_FIELDS[key]
    if key == "rank":
        # Как в справочнике: сначала порядок, при равном — название звания.
        # Без звания — в конце в обоих направлениях.
        descending = sort.startswith("-")
        rank_fields = (field, "military__rank__name")
        ordering = [
            F(name).desc(nulls_last=True) if descending else F(name).asc(nulls_last=True)
            for name in rank_fields
        ]
        return people.order_by(*ordering, "last_name", "first_name", "patronymic", "pk"), sort
    if sort.startswith("-"):
        return (
            people.order_by(f"-{field}", "last_name", "first_name", "patronymic", "pk"),
            sort,
        )
    return people.order_by(field, "last_name", "first_name", "patronymic", "pk"), sort
