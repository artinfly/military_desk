"""Дополнительная диагностика рабочей установки, без изменения конфигурации."""

from django.conf import settings
from django.core.checks import Tags, Warning, register


@register(Tags.security, deploy=True)
def installation_security(app_configs=None, **kwargs):
    warnings = []
    if "*" in settings.ALLOWED_HOSTS:
        warnings.append(Warning(
            "ALLOWED_HOSTS разрешает любое имя хоста.",
            hint="Укажите только адреса рабочей установки и проверьте настройки прокси.",
            id="core.W701",
        ))
    if settings.SECURE_PROXY_SSL_HEADER and not (
        settings.SESSION_COOKIE_SECURE and settings.CSRF_COOKIE_SECURE
    ):
        warnings.append(Warning(
            "Доверие к HTTPS-заголовку прокси включено, но защищённые cookie настроены не полностью.",
            hint="Проверьте TLS, настройку HTTPS и удаление клиентского X-Forwarded-Proto на прокси.",
            id="core.W702",
        ))
    if settings.SESSION_COOKIE_NAME == "sessionid" or settings.CSRF_COOKIE_NAME == "csrftoken":
        warnings.append(Warning(
            "Используются стандартные имена cookie.",
            hint="Если на одном хосте размещено несколько сервисов, назначьте каждому уникальные имена cookie.",
            id="core.W703",
        ))
    return warnings
