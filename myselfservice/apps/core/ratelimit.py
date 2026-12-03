"""
Grobe Ratenbegrenzung gegen automatisiertes Durchprobieren.

Fixed-Window-Zähler im Django-Cache, Schlüssel ist der angemeldete Benutzer, sonst die Client-IP.
Konfiguration: ``settings.RATELIMIT``. Der Standard-Cache (LocMemCache) gilt je Prozess, bei
mehreren Gunicorn-Workern ist die wirksame Grenze daher bis zu Workerzahl-mal höher.
"""
import ipaddress
import logging
import re
import time
from functools import lru_cache

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse

logger = logging.getLogger(__name__)

_proxy_warning_logged = False


@lru_cache(maxsize=None)
def _compile(pattern):
    return re.compile(pattern)


def client_ip(request):
    """
    Liefert die Client-IP oder None, wenn sie nicht verlässlich bestimmbar ist.

    Hinter einem Proxy teilen sich sonst alle Nutzer dessen Adresse. Ist ein ``X-Forwarded-For``
    vorhanden, aber ``TRUSTED_PROXY_COUNT`` nicht gesetzt, bleiben IP-Limits daher aus, statt
    alle Nutzer in einen Topf zu werfen.
    """
    global _proxy_warning_logged
    count = settings.RATELIMIT['TRUSTED_PROXY_COUNT']
    forwarded = [p.strip() for p in request.META.get('HTTP_X_FORWARDED_FOR', '').split(',') if p.strip()]

    if forwarded and count > 0:
        # Eintrag von rechts zählen: links davon kann der Client beliebige Adressen vorangestellt haben
        raw = forwarded[-count] if len(forwarded) >= count else forwarded[-1]
    elif forwarded:
        if not _proxy_warning_logged:
            _proxy_warning_logged = True
            logger.warning(
                "X-Forwarded-For vorhanden, aber TRUSTED_PROXY_COUNT=0: IP-basierte Rate-Limits sind "
                "inaktiv (REMOTE_ADDR=%s, X-Forwarded-For=%s). TRUSTED_PROXY_COUNT auf die Anzahl der "
                "vorgeschalteten Proxys setzen.",
                request.META.get('REMOTE_ADDR'), request.META.get('HTTP_X_FORWARDED_FOR'),
            )
        return None
    else:
        raw = request.META.get('REMOTE_ADDR')

    try:
        address = ipaddress.ip_address(raw)
    except ValueError:
        return None
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.version == 6:
        # Ein Angreifer bekommt ein ganzes /64-Netz, deshalb als Einheit zählen
        return str(ipaddress.ip_network(f'{address}/64', strict=False).network_address)
    return str(address)


def _bucket_key(key, window):
    now = time.time()
    return f'rl:{key}:{int(now // window)}', int(window - now % window) + 1


def _hit(key, window):
    """Zählt einen Treffer und liefert (Stand, Sekunden bis zum Fensterende)."""
    full_key, retry_after = _bucket_key(key, window)
    cache.add(full_key, 0, timeout=window)
    try:
        return cache.incr(full_key), retry_after
    except ValueError:  # Eintrag ist zwischen add() und incr() abgelaufen
        cache.set(full_key, 1, timeout=window)
        return 1, retry_after


class RateLimitMiddleware:
    """Gehört hinter ``AuthenticationMiddleware``, damit der Benutzer bekannt ist."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        config = settings.RATELIMIT
        if not config['ENABLED'] or request.path.startswith(tuple(config['EXEMPT_PREFIXES'])):
            return self.get_response(request)

        user = request.user if request.user.is_authenticated else None
        ip = client_ip(request)
        ip_key = f'ip:{ip}' if ip else None
        actor = f'user:{user.pk}' if user else ip_key

        blocked = self._exceeded_rule(request, config, ip_key, actor) or self._exceeded_error_budget(config, actor)
        if blocked:
            name, retry_after = blocked
            if config['MODE'] == 'enforce':
                response = HttpResponse(
                    'Zu viele Anfragen. Bitte versuchen Sie es später erneut.',
                    status=429, content_type='text/plain; charset=utf-8',
                )
                response['Retry-After'] = str(retry_after)
                return response

        response = self.get_response(request)

        error_limit = config['ERROR_BUDGET']
        # Fehlerantworten zählen: Durchprobieren von URLs und IDs erzeugt viele davon
        if actor and error_limit and 400 <= response.status_code < 600 and response.status_code != 429:
            count, _ = _hit(f'errors:{actor}', error_limit[1])
            if count == error_limit[0]:
                logger.warning("Rate-Limit 'errors' erreicht für %s (mode=%s)", actor, config['MODE'])
        return response

    @staticmethod
    def _exceeded_rule(request, config, ip_key, actor):
        for name, methods, pattern, limit, window, scope in config['RULES']:
            if methods and request.method not in methods:
                continue
            if not _compile(pattern).search(request.path):
                continue
            who = ip_key if scope == 'ip' else actor
            if not who:
                continue
            count, retry_after = _hit(f'{name}:{who}', window)
            if count > limit:
                if count == limit + 1:  # nur einmal je Fenster loggen, sonst läuft das Log voll
                    logger.warning("Rate-Limit '%s' überschritten für %s (mode=%s)", name, who, config['MODE'])
                return name, retry_after
        return None

    @staticmethod
    def _exceeded_error_budget(config, actor):
        error_limit = config['ERROR_BUDGET']
        if not actor or not error_limit:
            return None
        full_key, retry_after = _bucket_key(f'errors:{actor}', error_limit[1])
        if cache.get(full_key, 0) >= error_limit[0]:
            return 'errors', retry_after
        return None
