"""Отчёты в Excel: страница «Отчёты», скачивание из реестра и «Отчёт по фильтру»."""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views import View

from apps.personnel.filters import PersonFilterForm
from apps.personnel.services import search_people, sort_people

from .excel import build_sheets, build_workbook, xlsx_response
from .forms import PeriodForm, ReconciliationForm
from .registry import FILTER_REPORT_PERMISSIONS, available, get_report
from .services.counts import ACCOUNT_LABELS, account_statuses
from .services.filter_report import FILTER_REPORT_HEADERS, filter_report_rows


class FilterReportView(View):
    """«Отчёт по фильтру»: люди из списка карточек с теми же фильтрами и сортировкой."""

    def get(self, request):
        if not request.user.has_perms(FILTER_REPORT_PERMISSIONS):
            raise PermissionDenied("Нет доступа к учётным карточкам")
        form = PersonFilterForm(request.GET, user=request.user)
        if not form.is_valid():
            return HttpResponseBadRequest(
                "Не удалось сформировать отчёт: исправьте фильтры в списке карточек.",
                content_type="text/plain; charset=utf-8",
            )
        filters = form.cleaned_data
        people, _sort = sort_people(search_people(filters), request.GET.get("sort", ""))
        content = build_workbook(
            "Отчёт по фильтру", FILTER_REPORT_HEADERS, filter_report_rows(people)
        )
        today = timezone.localdate().strftime("%d.%m.%Y")
        return xlsx_response(content, f"Отчёт по фильтру {today}.xlsx")


class ReportListView(View):
    """Страница «Отчёты»: доступные отчёты; у отчётов с периодом — поля «с — по»."""

    def get(self, request):
        reports = available(request.user)
        if not reports:
            raise PermissionDenied("Нет доступа к отчётам")
        return render(
            request,
            "reports/report_list.html",
            {
                "page_title": "Отчёты",
                "reports": reports,
                "reconciliation_form": (
                    ReconciliationForm(user=request.user)
                    if any(report.slug == "reconciliation" for report in reports)
                    else None
                ),
            },
        )


def _form_error_message(form):
    """Пояснение по конкретному полю вместо общей ошибки периода."""
    errors = []
    for name, field_errors in form.errors.items():
        label = form.fields[name].label if name in form.fields else ""
        errors.extend(f"{label}: {error}" if label else str(error) for error in field_errors)
    return " ".join(errors)


def _parameters_sheet(report, params, warnings):
    now = timezone.now()
    if timezone.is_aware(now):
        now = timezone.localtime(now)
    rows = [["Дата формирования", now.strftime("%d.%m.%Y %H:%M:%S")]]
    if report.period:
        rows.extend([
            ["Отбор по полю", report.period],
            ["С", params.get("date_from") or "Без ограничения"],
            ["По", params.get("date_to") or "Без ограничения"],
            ["Границы периода", "Включительно"],
        ])
    rows.extend(warnings)
    return ("Параметры отчёта", ["Параметр", "Значение"], rows)


class ReportDownloadView(View):
    """Скачивание отчёта из реестра в Excel."""

    def get(self, request, slug):
        report = get_report(slug)
        if not report.is_allowed(request.user):
            raise PermissionDenied("Нет доступа к отчёту")
        form = (
            ReconciliationForm(request.GET, user=request.user)
            if slug == "reconciliation"
            else PeriodForm(request.GET)
        )
        if not form.is_valid():
            prefix = "Исправьте фильтры отчёта для сверки." if slug == "reconciliation" else "Исправьте параметры отчёта."
            messages.error(request, f"{prefix} {_form_error_message(form)}")
            return redirect("reports:list")
        warnings = []
        if slug in ("vus", "hired"):
            statuses = account_statuses()
            roles = ("reserved", "team", "general") if slug == "vus" else ("reserved", "team")
            unavailable = [role for role in roles if not statuses[role].available]
            if unavailable:
                details = " ".join(f"{ACCOUNT_LABELS[role]}: {statuses[role].message}" for role in unavailable)
                messages.error(request, f"Виды учёта не настроены корректно. {details}")
                return redirect("reports:list")
            warnings = [[f"Настройка: {ACCOUNT_LABELS[role]}", statuses[role].message]
                        for role in roles if statuses[role].message]
        sheets = report.build(form.cleaned_data)
        if report.period or warnings:
            sheets.append(_parameters_sheet(report, form.cleaned_data, warnings))
        content = build_sheets(sheets)
        today = timezone.localdate().strftime("%d.%m.%Y")
        return xlsx_response(content, f"{report.title} {today}.xlsx")
