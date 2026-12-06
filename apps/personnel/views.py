"""Страницы учётных карточек: список, карточка с вкладками, правка карточки и разделов.

Смотреть может пользователь с правом просмотра карточек; добавлять, менять и удалять — у кого есть права
Django на соответствующую модель (personnel.change_person, military.add_commissariatregistration…).
"""

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import DetailView, ListView

from apps.core.display import EMPTY, display_value, field_label, field_rows
from apps.reports.registry import FILTER_REPORT_PERMISSIONS

from .filters import PersonFilterForm
from .forms import GENERAL_FIELDSETS, PersonForm
from .models import Person
from .revisions import card_revision, revision_matches
from .sections import MILITARY, PERSONAL, all_sections, get_section
from .services import search_people, sort_people

# Колонки списка: (ключ сортировки или None, заголовок)
COLUMNS = [
    ("tab_number", "Таб. номер"),
    ("name", "ФИО"),
    ("rank", "Звание"),
    (None, "Пол"),
    ("birth_date", "Дата рождения"),
    ("dismissal_date", "Дата увольнения"),
    ("duty", "Военная обязанность"),
    ("department", "Место работы"),
    (None, "Приказ о бронировании"),
    (None, "Бронь"),
    (None, "СВО"),
]


def require_perm(user, perm):
    if not user.has_perm(perm):
        raise PermissionDenied("Недостаточно прав")


def card_url(person, tab="general"):
    url = reverse("personnel:detail", args=[person.pk])
    return url if tab == "general" else f"{url}?tab={tab}"


def mark_changed(person, user):
    """Отметить в карточке, кто и когда её изменил (при правке любого раздела)."""
    Person.objects.filter(pk=person.pk).update(
        updated_at=timezone.now(), updated_by=user
    )


def bound_fieldsets(form, fieldsets):
    """[(заголовок, [поля формы]), …] для вывода формы по группам."""
    return [(title, [form[name] for name in names]) for title, names in fieldsets]


# --- Список ---


class ViewPersonRequired:
    """Смотреть карточки — только с правом personnel.view_person."""

    def dispatch(self, request, *args, **kwargs):
        require_perm(request.user, "personnel.view_person")
        return super().dispatch(request, *args, **kwargs)


class PersonListView(ViewPersonRequired, ListView):
    """Список учётных карточек с фильтрами (как главное окно старой программы)."""

    template_name = "personnel/person_list.html"
    paginate_by = 50
    extra_context = {"page_title": "Учётные карточки"}

    def get_queryset(self):
        self.can_view_military = self.request.user.has_perm(
            "military.view_militaryrecord"
        )
        self.form = PersonFilterForm(self.request.GET, user=self.request.user)
        if not self.form.is_valid():
            self.sort = "name"
            return Person.objects.none()
        filters = self.form.cleaned_data
        people, self.sort = sort_people(
            search_people(filters), self.request.GET.get("sort", "")
        )
        if not self.can_view_military and self.sort.lstrip("-") in ("rank", "duty"):
            people, self.sort = sort_people(people, "name")
        return people

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        params = self.request.GET.copy()
        params.pop("page", None)
        params.pop("sort", None)
        context.update(
            form=self.form,
            sort=self.sort,
            columns=[
                {
                    "title": title,
                    "key": key,
                    "active": key and self.sort.lstrip("-") == key,
                    "descending": self.sort.startswith("-"),
                    # Повторный клик по той же колонке меняет направление
                    "next": f"-{key}" if key and self.sort == key else key,
                }
                for key, title in COLUMNS
                if self.can_view_military
                or title
                not in (
                    "Звание",
                    "Военная обязанность",
                    "Приказ о бронировании",
                    "Бронь",
                )
            ],
            filter_params=params.urlencode(),
            has_filters=any(
                v for k, v in self.request.GET.items() if k not in ("page", "sort")
            ),
            can_view_military=self.can_view_military,
            can_export=self.request.user.has_perms(FILTER_REPORT_PERMISSIONS)
            and not self.form.errors,
            can_add=self.request.user.has_perm("personnel.add_person"),
        )
        return context


# --- Карточка ---


class PersonDetailView(ViewPersonRequired, DetailView):
    """Карточка с вкладками; открытая вкладка — в адресе (?tab=…)."""

    template_name = "personnel/person_detail.html"
    queryset = Person.objects.select_related("department", "updated_by")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        person, user = self.object, self.request.user
        tab = self.request.GET.get("tab", "general")
        # Вкладки разделов — только те, что пользователю можно смотреть
        sections = [s for s in all_sections() if user.has_perm(s.perm("view"))]
        context.update(
            page_title=person.full_name,
            tab=tab,
            tab_groups=[
                (group, items)
                for group in (PERSONAL, MILITARY)
                if (items := [s for s in sections if s.group == group])
            ],
            military=(
                getattr(person, "military", None)
                if user.has_perm("military.view_militaryrecord")
                else None
            ),
            can_change_person=user.has_perm("personnel.change_person"),
            can_delete_person=user.has_perm("personnel.delete_person"),
        )
        if tab == "general":
            context["general"] = [
                (title, field_rows(person, names)) for title, names in GENERAL_FIELDSETS
            ]
            return context

        section = get_section(tab)
        require_perm(user, section.perm("view"))
        context.update(
            section=section,
            can_add=user.has_perm(section.perm("add")),
            can_change=user.has_perm(section.perm("change")),
            can_delete=user.has_perm(section.perm("delete")),
        )
        if section.single:
            record = section.items(person).first()  # со справочниками одним запросом
            context["record"] = record
            if record:
                context["record_fieldsets"] = [
                    (title, field_rows(record, names))
                    for title, names in section.fieldsets
                ]
        else:
            context["headers"] = [
                "Адрес" if col == "__str__" else field_label(section.model, col)
                for col in section.columns
            ]
            context["rows"] = [
                (
                    item,
                    [
                        (
                            str(item) or EMPTY
                            if col == "__str__"
                            else display_value(item, col)
                        )
                        for col in section.columns
                    ],
                )
                for item in section.items(person)
            ]
        return context


SAVE_ERROR = "Не удалось сохранить данные: запись уже существует или связанные данные изменились. Проверьте поля и повторите попытку."
CONFLICT = "Данные изменились после открытия формы или запись была удалена. Изменения не сохранены. Откройте актуальную карточку и повторите действие."


def conflict_response(request, cancel_url):
    return render(request, "personnel/conflict.html", {
        "page_title": "Конфликт изменений",
        "conflict_message": CONFLICT,
        "cancel_url": cancel_url,
    }, status=409)


def find_person(pk, *, lock=False):
    people = Person.objects.all()
    if lock:
        people = people.select_for_update()
    return people.filter(pk=pk).first()


class PersonFormView(View):
    """Добавление и правка основных данных с проверкой версии под блокировкой."""

    template_name = "personnel/person_form.html"

    def dispatch(self, request, *args, **kwargs):
        require_perm(request.user, "personnel.view_person")
        require_perm(request.user, "personnel.change_person" if "pk" in kwargs else "personnel.add_person")
        return super().dispatch(request, *args, **kwargs)

    def render(self, form, revision="", *, conflict=False):
        return render(self.request, self.template_name, {
            "form": form,
            "fieldsets": bound_fieldsets(form, GENERAL_FIELDSETS),
            "person": self.person,
            "page_title": self.person.full_name if self.person else "Новая учётная карточка",
            "cancel_url": card_url(self.person) if self.person else reverse("personnel:list"),
            "revision": revision,
            "conflict_message": CONFLICT if conflict else "",
        }, status=409 if conflict else 200)

    def get(self, request, *args, **kwargs):
        self.person = get_object_or_404(Person, pk=kwargs["pk"]) if "pk" in kwargs else None
        revision = card_revision(request, self.person) if self.person else ""
        return self.render(PersonForm(instance=self.person), revision)

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        self.person = find_person(kwargs["pk"], lock=True) if "pk" in kwargs else None
        if "pk" in kwargs and self.person is None:
            return conflict_response(request, reverse("personnel:list"))
        revision = request.POST.get("revision", "")
        conflict = self.person is not None and not revision_matches(request, self.person)
        form = PersonForm(request.POST, instance=self.person)
        if conflict:
            return self.render(form, revision, conflict=True)
        if not form.is_valid():
            return self.render(form, revision)
        try:
            # Отдельная точка сохранения: ошибка уникальности не ломает внешнюю транзакцию.
            with transaction.atomic():
                person = form.save(commit=False)
                person.updated_by = request.user
                person.save()
        except IntegrityError:
            form.add_error(None, SAVE_ERROR)
            return self.render(form, revision)
        messages.success(request, "Карточка сохранена" if self.person else "Карточка создана")
        return redirect(card_url(person))


class PersonDeleteView(View):
    template_name = "personnel/confirm_delete.html"

    def dispatch(self, request, *args, **kwargs):
        require_perm(request.user, "personnel.view_person")
        require_perm(request.user, "personnel.delete_person")
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        person = get_object_or_404(Person, pk=kwargs["pk"])
        return render(request, self.template_name, {
            "page_title": "Удаление карточки",
            "question": f"Удалить учётную карточку «{person}» со всеми разделами?",
            "cancel_url": card_url(person),
            "revision": card_revision(request, person, whole_card=True),
        })

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        person = find_person(kwargs["pk"], lock=True)
        if person is None:
            return conflict_response(request, reverse("personnel:list"))
        if not revision_matches(request, person, whole_card=True):
            return conflict_response(request, card_url(person))
        name = str(person)
        try:
            with transaction.atomic():
                person.delete()
        except (ProtectedError, IntegrityError):
            messages.error(request, "Карточку не удалось удалить: проверьте связанные записи.")
            return redirect(reverse("personnel:detail", args=[kwargs["pk"]]))
        messages.success(request, f"Карточка «{name}» удалена")
        return redirect("personnel:list")


# --- Разделы карточки ---


class SectionFormView(View):
    """Добавление и правка записи раздела с проверкой версии карточки и записи."""

    template_name = "personnel/section_form.html"

    def dispatch(self, request, *args, **kwargs):
        require_perm(request.user, "personnel.view_person")
        self.section = get_section(kwargs["slug"])
        require_perm(request.user, self.section.perm("view"))
        if self.section.single:
            if not any(request.user.has_perm(self.section.perm(action)) for action in ("add", "change")):
                raise PermissionDenied("Недостаточно прав")
        else:
            require_perm(request.user, self.section.perm("change" if "item" in kwargs else "add"))
        return super().dispatch(request, *args, **kwargs)

    def find_item(self, kwargs, *, lock=False):
        items = self.section.model.objects.filter(person=self.person)
        if lock:
            items = items.select_for_update()
        if self.section.single:
            return items.first()
        if "item" in kwargs:
            return items.filter(pk=kwargs["item"]).first()
        return None

    def render(self, form, revision, *, conflict=False):
        title = self.section.title
        fieldsets = self.section.fieldsets or ((None, tuple(form.fields)),)
        return render(self.request, self.template_name, {
            "form": form,
            "fieldsets": bound_fieldsets(form, fieldsets),
            "person": self.person,
            "section": self.section,
            "page_title": f"{title}: {'изменение' if self.item else 'добавление'}",
            "cancel_url": card_url(self.person, self.section.slug),
            "revision": revision,
            "conflict_message": CONFLICT if conflict else "",
        }, status=409 if conflict else 200)

    def get(self, request, *args, **kwargs):
        self.person = get_object_or_404(Person, pk=kwargs["pk"])
        self.item = self.find_item(kwargs)
        if "item" in kwargs and self.item is None:
            raise Http404("Запись раздела не найдена")
        require_perm(request.user, self.section.perm("change" if self.item else "add"))
        revision = card_revision(request, self.person, self.item)
        return self.render(self.section.form_class()(instance=self.item), revision)

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        self.person = find_person(kwargs["pk"], lock=True)
        if self.person is None:
            return conflict_response(request, reverse("personnel:list"))
        self.item = self.find_item(kwargs, lock=True)
        if "item" in kwargs and self.item is None:
            return conflict_response(request, card_url(self.person, self.section.slug))
        # Для одиночного раздела право добавления не даёт права менять уже созданную запись.
        require_perm(request.user, self.section.perm("change" if self.item else "add"))
        revision = request.POST.get("revision", "")
        conflict = not revision_matches(request, self.person, self.item)
        form = self.section.form_class()(request.POST, instance=self.item)
        if conflict:
            return self.render(form, revision, conflict=True)
        if not form.is_valid():
            return self.render(form, revision)
        try:
            with transaction.atomic():
                item = form.save(commit=False)
                item.person = self.person
                item.save()
                mark_changed(self.person, request.user)
        except IntegrityError:
            form.add_error(None, SAVE_ERROR)
            return self.render(form, revision)
        messages.success(request, f"{self.section.title}: сохранено")
        return redirect(card_url(self.person, self.section.slug))


class SectionDeleteView(View):
    template_name = "personnel/confirm_delete.html"

    def dispatch(self, request, *args, **kwargs):
        require_perm(request.user, "personnel.view_person")
        self.section = get_section(kwargs["slug"])
        require_perm(request.user, self.section.perm("view"))
        require_perm(request.user, self.section.perm("delete"))
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        person = get_object_or_404(Person, pk=kwargs["pk"])
        item = get_object_or_404(self.section.model, pk=kwargs["item"], person=person)
        return render(request, self.template_name, {
            "page_title": f"{self.section.title}: удаление",
            "question": f"Удалить запись «{item}» из раздела «{self.section.title}»?",
            "cancel_url": card_url(person, self.section.slug),
            "revision": card_revision(request, person, item),
        })

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        person = find_person(kwargs["pk"], lock=True)
        if person is None:
            return conflict_response(request, reverse("personnel:list"))
        item = self.section.model.objects.select_for_update().filter(
            pk=kwargs["item"], person=person
        ).first()
        cancel_url = card_url(person, self.section.slug)
        if item is None or not revision_matches(request, person, item):
            return conflict_response(request, cancel_url)
        try:
            with transaction.atomic():
                item.delete()
                mark_changed(person, request.user)
        except (ProtectedError, IntegrityError):
            messages.error(request, "Запись используется и не может быть удалена")
        else:
            messages.success(request, f"{self.section.title}: запись удалена")
        return redirect(cancel_url)
