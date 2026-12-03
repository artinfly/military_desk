"""Численность работающих по воинскому учёту (главная страница и отчёт).

Правила отбора сохранены; недоступные показатели отделены от нулевых.
"""

from collections import Counter
from dataclasses import dataclass, field

from django.db.models import Count, Q
from django.utils import timezone

from apps.legacy.hr_source import BK_COUNT_LABEL
from apps.legacy.models import ImportBatch
from apps.military.account_codes import account_code
from apps.references.models import SpecialAccountType

from .common import (
    IS_CONSCRIPT,
    IS_LIABLE,
    OFFICER,
    account,
    is_driver,
    working_people,
)

# Показатель -> условие отбора среди работающих
CONDITIONS = {
    "total": Q(),
    "liable": IS_LIABLE,
    "liable_officers": IS_LIABLE & OFFICER,
    "officers": OFFICER,
    "drivers": IS_LIABLE & is_driver(),
    "conscripts": IS_CONSCRIPT & Q(military__special_account_type__isnull=True),
}

ACCOUNT_LABELS = {
    "reserved": "Спец. учёт",
    "team": "Команда",
    "general": "Общий учёт",
}


@dataclass(frozen=True)
class AccountStatus:
    available: bool
    message: str = ""


def account_statuses():
    """Проверка соответствия настроек справочнику одним запросом.

    Недействующая, но существующая запись остаётся источником исторических
    связей: её численность не скрываем, а показываем предупреждение.
    """
    codes = {role: account_code(role) for role in ACCOUNT_LABELS}
    occurrences = Counter(code for code in codes.values() if code)
    existing = dict(
        SpecialAccountType.objects.filter(code__in=occurrences).values_list(
            "code", "is_active"
        )
    )
    statuses = {}
    for role, code in codes.items():
        if not code:
            status = AccountStatus(False, "Код вида учёта не настроен.")
        elif occurrences[code] > 1:
            status = AccountStatus(False, "Один код назначен нескольким видам учёта.")
        elif code not in existing:
            status = AccountStatus(False, "Настроенный код отсутствует в справочнике.")
        elif not existing[code]:
            status = AccountStatus(True, "Запись справочника недействующая; учтены существующие связи.")
        else:
            status = AccountStatus(True)
        statuses[role] = status
    return statuses


@dataclass
class Figure:
    """Плашка: главное число и уточнения под ним («из них офицеры»)."""

    title: str
    value: int | None
    details: list = field(default_factory=list)
    warning: str = ""


def headcount():
    """Все показатели одним запросом: {показатель: число}."""
    conditions = {
        **CONDITIONS,
        "reserved": account("reserved"),
        "reserved_officers": account("reserved") & IS_LIABLE & OFFICER,
        "team": account("team") & IS_LIABLE,
        "team_officers": account("team") & IS_LIABLE & OFFICER,
    }
    return working_people().aggregate(
        **{key: Count("pk", filter=cond or None) for key, cond in conditions.items()}
    )


def figures(counts=None, *, statuses=None):
    """Единое представление показателей для главной страницы и Excel."""
    c = headcount() if counts is None else counts
    statuses = account_statuses() if statuses is None else statuses

    def account_figure(role, title):
        status = statuses[role]
        return Figure(
            title,
            c[role] if status.available else None,
            [("офицеров", c[f"{role}_officers"] if status.available else None)],
            warning=status.message,
        )

    return [
        Figure("Работающих", c["total"]),
        Figure(
            "Военнообязанных",
            c["liable"],
            [("офицеров", c["liable_officers"]), ("водителей", c["drivers"])],
        ),
        account_figure("reserved", "Забронировано"),
        account_figure("team", "Команда"),
        Figure("Офицеров всего", c["officers"]),
        Figure("Призывников без вида учёта", c["conscripts"]),
    ]


def _date_time(value):
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    return value.strftime("%d.%m.%Y %H:%M:%S")


def report_sheets(params):
    """Существующая таблица и отдельный лист с датами, правилами и предупреждениями."""
    generated_at = timezone.now()
    statuses = account_statuses()
    rows = []
    for figure in figures(statuses=statuses):
        rows.append([figure.title, figure.value])
        rows.extend([f"   из них {name}", value] for name, value in figure.details)
    last = (
        ImportBatch.objects.filter(
            kind__in=("hr", "hr_zip", "hr_zip_extended"), counts__has_key=BK_COUNT_LABEL
        )
        .order_by("-created_at", "-pk")
        .values_list("counts", "created_at")
        .first()
    )
    bk_value = last[0][BK_COUNT_LABEL] if last is not None else None
    rows.insert(1, [BK_COUNT_LABEL, bk_value])
    methodology = [
        ["Дата формирования", _date_time(generated_at)],
        ["Дата загрузки значения БК", _date_time(last[1]) if last else "Нет сохранённого значения"],
        ["Работающих", "Карточки без даты увольнения. Внешние совместители отдельно не исключаются."],
        [BK_COUNT_LABEL, "Последняя успешная кадровая загрузка, содержащая число БК. Это дата загрузки, а не дата формирования кадровой выгрузки."],
        ["Военнообязанных", "Работающие с военной обязанностью «Военнообязанный»."],
        ["Военнообязанных: из них офицеров", "Военнообязанные с отметкой «Офицерское» у звания."],
        ["Военнообязанных: из них водителей", "Военнообязанные; должность начинается на «Водитель автомобиля» или «Тракторист»."],
        ["Забронировано", "Работающие с настроенным кодом специального учёта; отметка «Забронирован» и военная обязанность отдельно не проверяются."],
        ["Забронировано: из них офицеров", "Работающие военнообязанные с кодом специального учёта и офицерским званием."],
        ["Команда", "Работающие военнообязанные с настроенным кодом команды."],
        ["Команда: из них офицеров", "Работающие военнообязанные с кодом команды и офицерским званием."],
        ["Офицеров всего", "Все работающие с офицерским званием независимо от военной обязанности."],
        ["Призывников без вида учёта", "Работающие с военной обязанностью «Призывник» и незаполненным видом учёта."],
        ["Пустое значение", "Показатель недоступен: отсутствует значение БК или некорректна настройка вида учёта. Ноль означает, что отбор не нашёл записей."],
        ["Методика", "Условия отбора сохранены до согласования с ответственными сотрудниками; различия между показателями могут быть закономерными."],
    ]
    for role, label in ACCOUNT_LABELS.items():
        status = statuses[role]
        methodology.append([f"Настройка: {label}", status.message or "Код найден в действующем справочнике."])
    return [
        ("Численность", ["Показатель", "Количество"], rows),
        ("Методика расчёта", ["Показатель / параметр", "Правило / значение"], methodology),
    ]
