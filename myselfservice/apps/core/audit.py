"""Audit-Log: django-auditlog für Datenänderungen, Logger 'audit' für An- und Abmeldungen."""
import logging

from auditlog.middleware import AuditlogMiddleware
from auditlog.registry import auditlog
from auditlog.signals import accessed
from django.apps import apps
from django.conf import settings
from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed

logger = logging.getLogger('audit')


def mask_all(value):
    """Der Standard von django-auditlog verdeckt nur die erste Hälfte eines Werts."""
    return '***'


def remote_address(request):
    """Client-IP; X-Forwarded-For zählt nur so weit, wie eigene Proxys davorstehen."""
    if request is None:
        return None
    count = settings.RATELIMIT['TRUSTED_PROXY_COUNT']
    forwarded = [p.strip() for p in request.META.get('HTTP_X_FORWARDED_FOR', '').split(',') if p.strip()]
    if count > 0 and len(forwarded) >= count:
        return forwarded[-count]
    return request.META.get('REMOTE_ADDR')


class AuditMiddleware(AuditlogMiddleware):
    @staticmethod
    def _get_remote_addr(request):
        return remote_address(request)


def log_access(instance):
    """Protokolliert, dass Zugangsdaten angezeigt oder heruntergeladen wurden."""
    accessed.send(sender=type(instance), instance=instance)


def _log_login(sender, request, user, **kwargs):
    logger.info('Anmeldung: user=%s ip=%s', user, remote_address(request))


def _log_logout(sender, request, user, **kwargs):
    logger.info('Abmeldung: user=%s ip=%s', user, remote_address(request))


def _log_login_failed(sender, credentials, request=None, **kwargs):
    logger.warning(
        'Fehlgeschlagene Anmeldung: user=%r ip=%s', credentials.get('username'), remote_address(request)
    )


def register():
    for label in ('guests.GuestAccount', 'eduroam.EduroamAccount', 'emaildevice.EmailDevice',
                  'iotdevices.IotDeviceAccount', 'events.EventGuest', 'vlanoverride.VlanOverride'):
        auditlog.register(apps.get_model(label), mask_fields=['password'], exclude_fields=['updated_at'])
    auditlog.register(apps.get_model('events.Event'), mask_fields=['seed'], exclude_fields=['updated_at'])
    for label in ('fwconfig.FirewallRule', 'fwconfig.FirewallRuleChange', 'emaildevice.UserProfile'):
        auditlog.register(apps.get_model(label), exclude_fields=['updated_at'])
    auditlog.register(
        apps.get_model('auth.User'), mask_fields=['password'], exclude_fields=['last_login'],
        m2m_fields={'groups', 'user_permissions'},
    )
    auditlog.register(apps.get_model('auth.Group'), m2m_fields={'permissions'})

    user_logged_in.connect(_log_login, dispatch_uid='audit_login')
    user_logged_out.connect(_log_logout, dispatch_uid='audit_logout')
    user_login_failed.connect(_log_login_failed, dispatch_uid='audit_login_failed')
