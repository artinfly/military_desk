from django import forms

from apps.core.forms import DateInput
from apps.core.widgets import ReferenceSelect
from apps.references.models import Department, MilitaryCommissariat


class PeriodForm(forms.Form):
    """Период отчёта; пустые границы не ограничивают."""

    date_from = forms.DateField(label="С", required=False, widget=DateInput)
    date_to = forms.DateField(label="По", required=False, widget=DateInput)

    def clean(self):
        data = super().clean()
        start, end = data.get("date_from"), data.get("date_to")
        if start and end and start > end:
            raise forms.ValidationError("Начало периода позже конца.")
        return data


class ReconciliationForm(PeriodForm):
    """Необязательные фильтры сверки; выбор из действующих справочников."""

    commissariat = forms.ModelChoiceField(
        queryset=MilitaryCommissariat.objects.active(),
        label="Военкомат",
        required=False,
        empty_label="Все военкоматы",
        widget=ReferenceSelect("commissariats"),
    )
    department = forms.ModelChoiceField(
        queryset=Department.objects.active(),
        label="Подразделение",
        required=False,
        empty_label="Все подразделения",
        widget=ReferenceSelect("departments"),
    )

    FILTER_PERMISSIONS = {
        "commissariat": "references.view_militarycommissariat",
        "department": "references.view_department",
    }

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.forbidden_filters = {
            name
            for name, perm in self.FILTER_PERMISSIONS.items()
            if not user.has_perm(perm)
        }
        for name in self.forbidden_filters:
            self.fields.pop(name)

    def clean(self):
        data = super().clean()
        if any(self.data.get(self.add_prefix(name)) for name in self.forbidden_filters):
            raise forms.ValidationError("Недостаточно прав для выбранных фильтров.")
        return data

    def reference_filters(self):
        return [self[name] for name in self.FILTER_PERMISSIONS if name in self.fields]
