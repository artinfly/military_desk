"""Контроль версии без изменения схемы БД и без персональных данных в токене."""

import json

from django.utils.crypto import constant_time_compare, salted_hmac

from .sections import all_sections


def _snapshot(instance):
    if instance is None:
        return None
    # attname читает ID внешнего ключа, а не связанный объект.
    return [instance._meta.label_lower, [
        [field.attname, getattr(instance, field.attname)]
        for field in instance._meta.concrete_fields
    ]]


def card_revision(request, person, item=None, *, whole_card=False):
    payload = [str(request.user.pk), request.path, _snapshot(person), _snapshot(item)]
    if whole_card:
        # При удалении проверяем также состав и значения всех разделов.
        payload.append([
            [section.slug, [_snapshot(row) for row in section.model.objects.filter(person=person).order_by("pk")]]
            for section in all_sections()
        ])
    data = json.dumps(payload, ensure_ascii=False, default=str, separators=(",", ":"))
    return salted_hmac("personnel.card-revision.v1", data, algorithm="sha256").hexdigest()


def revision_matches(request, person, item=None, *, whole_card=False):
    submitted = request.POST.get("revision", "")
    return len(submitted) == 64 and constant_time_compare(
        submitted, card_revision(request, person, item, whole_card=whole_card)
    )
