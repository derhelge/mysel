from datetime import date

from auditlog.models import LogEntry
from django.conf import settings
from django.contrib.auth.models import Permission
from django.core.cache import cache
from django.test import TestCase, RequestFactory, override_settings
from django.contrib.auth import get_user_model
from allauth.socialaccount.models import SocialAccount, SocialLogin

from apps.core.adapters import CustomSocialAccountAdapter
from apps.core.ratelimit import client_ip
from apps.eduroam.models import EduroamAccount
from apps.events.models import Event, EventGuest

User = get_user_model()

class KeycloakPermissionMappingTest(TestCase):
    """Prüft das Rollen->Permission-Mapping im Adapter ohne echten Keycloak."""

    def setUp(self):
        self.factory = RequestFactory()
        self.adapter = CustomSocialAccountAdapter()

    def _sociallogin(self, roles):
        user = User(username='testuser1@example.org', email='testuser1@example.org')
        account = SocialAccount(
            provider='keycloak',
            uid='keycloak-1',
            extra_data={
                'userinfo': {
                    'email': 'testuser1@example.org',
                    'given_name': 'Test',
                    'family_name': 'User',
                    'resource_access': {'django': {'roles': roles}},
                }
            },
        )
        return SocialLogin(user=user, account=account)

    def test_mapped_role_grants_permission(self):
        sociallogin = self._sociallogin(['B_MYSEL_EDUROAM_ACCESS'])
        self.adapter.pre_social_login(self.factory.get('/'), sociallogin)

        self.assertTrue(
            sociallogin.user.user_permissions.filter(codename='eduroam_access').exists()
        )

    def test_unmapped_role_grants_no_permission(self):
        sociallogin = self._sociallogin(['SOME_UNKNOWN_ROLE'])
        self.adapter.pre_social_login(self.factory.get('/'), sociallogin)

        self.assertEqual(sociallogin.user.user_permissions.count(), 0)

    def test_revoked_role_removes_permission_and_keeps_unmanaged_ones(self):
        sociallogin = self._sociallogin(['B_MYSEL_EDUROAM_ACCESS'])
        self.adapter.pre_social_login(self.factory.get('/'), sociallogin)
        user = sociallogin.user
        user.user_permissions.add(Permission.objects.get(codename='view_user'))

        # Einzelne Rolle als String, wie ihn manche IdPs liefern
        again = self._sociallogin('B_MYSEL_GUEST_ACCESS')
        again.user = user
        self.adapter.pre_social_login(self.factory.get('/'), again)

        self.assertEqual(
            {p.codename for p in user.user_permissions.all()}, {'sponsoring_access', 'view_user'}
        )


class OidcOnlyTest(TestCase):
    """Kein Weg an OIDC vorbei: weder allauth-Passwortseiten noch Admin-Formular."""

    def test_local_account_pages_are_gone(self):
        for url in ['/accounts/password/reset/', '/accounts/password/set/', '/accounts/email/']:
            self.assertEqual(self.client.get(url).status_code, 404, url)

    def test_password_login_is_refused(self):
        User.objects.create_user(username='u@example.org', password='pw-123456789')
        for url in ['/accounts/login/', '/admin/login/']:
            self.client.post(url, {'login': 'u@example.org', 'username': 'u@example.org',
                                   'password': 'pw-123456789'})
        self.assertNotIn('_auth_user_id', self.client.session)


class AuditLogTest(TestCase):
    def test_change_is_logged_with_actor_and_without_password(self):
        user = User.objects.create_user(username='host@example.org', password='pw')
        user.user_permissions.add(Permission.objects.get(codename='eduroam_access'))
        self.client.force_login(user)
        headers = {'REMOTE_ADDR': '192.0.2.7', 'HTTP_X_FORWARDED_FOR': '6.6.6.6'}
        self.client.post('/eduroam/create/', {'comment': 'Laptop'}, **headers)
        account = EduroamAccount.objects.get()
        self.client.get(f'/eduroam/{account.pk}/', **headers)

        entries = LogEntry.objects.get_for_object(account)
        self.assertEqual({e.action for e in entries}, {LogEntry.Action.CREATE, LogEntry.Action.ACCESS})
        for entry in entries:
            self.assertEqual((entry.actor, entry.remote_addr), (user, '192.0.2.7'))
            self.assertNotIn(account.password[:4], str(entry.changes))
            self.assertNotIn(account.password[-4:], str(entry.changes))

    def test_bulk_event_delete_is_logged_per_guest(self):
        event = Event.objects.create(
            name='Tagung', contact='a@example.org', number=2, nameprefix='tag',
            creator=User.objects.create_user(username='c@example.org'),
            start_date=date.today(), end_date=date.today(),
        )
        event.generate_accounts()
        event.delete()
        for guest in EventGuest.objects.all():
            self.assertTrue(
                LogEntry.objects.get_for_object(guest).filter(action=LogEntry.Action.UPDATE).exists()
            )

class SignupAndAccountLinkingSecurityTest(TestCase):
    """Lokale Selbstregistrierung gesperrt; SSO-Logins landen immer im Konto mit dem IdP-Benutzernamen."""

    def setUp(self):
        self.factory = RequestFactory()
        self.adapter = CustomSocialAccountAdapter()

    def _sociallogin(self, username, uid):
        account = SocialAccount(
            provider='keycloak', uid=uid,
            extra_data={'userinfo': {'email': username, 'given_name': 'Max', 'family_name': 'Mustermann'}},
        )
        return SocialLogin(user=User(username=username, email=username), account=account)

    def _login(self, username, uid):
        sociallogin = self._sociallogin(username, uid)
        sociallogin.lookup()
        self.adapter.pre_social_login(self.factory.get('/'), sociallogin)
        return sociallogin.user

    def test_local_signup_is_closed(self):
        response = self.client.post('/accounts/signup/', {
            'username': 'selfregistered', 'email': 'x@example.org',
            'password1': 'Zx9!probe-Passw0rd-long', 'password2': 'Zx9!probe-Passw0rd-long',
        })
        self.assertFalse(User.objects.filter(username='selfregistered').exists())
        self.assertNotEqual(response.status_code, 302)

    def test_social_signup_stays_open(self):
        self.assertTrue(self.adapter.is_open_for_signup(
            self.factory.get('/'), self._sociallogin('neu@example.org', 'u-1')))

    def test_repeated_logins_keep_one_user_with_idp_username(self):
        # Erstlogin, Folge-Login, Login mit anderer uid: nie eine Dublette ohne Domain
        # ("max.mustermann", "max.mustermann2").
        for uid in ('sub-1', 'sub-1', 'sub-2'):
            user = self._login('max.mustermann@example.org', uid)
            self.assertEqual(user.username, 'max.mustermann@example.org')
        self.assertEqual(User.objects.count(), 1)

    def test_existing_user_with_local_password_is_reused(self):
        existing = User.objects.create_user('max.mustermann@example.org', password='Admin-Passw0rd!')
        user = self._login('max.mustermann@example.org', 'sub-1')

        self.assertEqual(user.pk, existing.pk)
        self.assertEqual(User.objects.count(), 1)
        self.assertTrue(SocialAccount.objects.filter(user=existing, uid='sub-1').exists())


def ratelimit_config(**overrides):
    return {**settings.RATELIMIT, 'ENABLED': True, **overrides}


class RateLimitTest(TestCase):
    """Grobe Ratenbegrenzung (apps/core/ratelimit.py)."""

    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.factory = RequestFactory()

    @override_settings(RATELIMIT=ratelimit_config(
        RULES=[('applicate', ['POST'], r'^/guests/applicate/', 2, 60, 'ip')]))
    def test_ip_rule_blocks_after_limit_with_retry_after(self):
        codes = [self.client.post('/guests/applicate/', {}).status_code for _ in range(3)]
        self.assertEqual(codes, [200, 200, 429])
        response = self.client.post('/guests/applicate/', {})
        self.assertEqual(response.status_code, 429)
        self.assertGreaterEqual(int(response['Retry-After']), 1)

    @override_settings(RATELIMIT=ratelimit_config(
        RULES=[('write', ['POST'], r'', 2, 60, 'actor')]))
    def test_authenticated_requests_are_counted_per_user_not_per_ip(self):
        first = User.objects.create_user('first', password='x')
        second = User.objects.create_user('second', password='x')
        self.client.force_login(first)
        codes = [self.client.post('/guests/applicate/').status_code for _ in range(3)]
        self.assertEqual(codes[-1], 429)
        self.client.force_login(second)  # gleiche IP, anderer Benutzer
        self.assertNotEqual(self.client.post('/guests/applicate/').status_code, 429)

    @override_settings(RATELIMIT=ratelimit_config(RULES=[], ERROR_BUDGET=(2, 60)))
    def test_error_budget_blocks_probing(self):
        with self.assertLogs('apps.core.ratelimit', level='WARNING') as logs:
            codes = [self.client.get(f'/does-not-exist-{i}/').status_code for i in range(4)]
        self.assertEqual(codes, [404, 404, 429, 429])
        self.assertEqual(len(logs.output), 1)  # einmal je Fenster, kein Log-Flooding
        self.assertIn("'errors'", logs.output[0])

    @override_settings(RATELIMIT=ratelimit_config(RULES=[], ERROR_BUDGET=(1, 60)))
    def test_static_and_media_are_exempt(self):
        codes = {self.client.get(f'/static/missing-{i}.css').status_code for i in range(5)}
        self.assertNotIn(429, codes)

    @override_settings(RATELIMIT=ratelimit_config(
        RULES=[('applicate', ['POST'], r'^/guests/applicate/', 1, 60, 'ip')], MODE='log'))
    def test_log_mode_only_logs(self):
        with self.assertLogs('apps.core.ratelimit', level='WARNING') as logs:
            codes = [self.client.post('/guests/applicate/', {}).status_code for _ in range(3)]
        self.assertNotIn(429, codes)
        self.assertIn('mode=log', logs.output[0])

    @override_settings(RATELIMIT=ratelimit_config(
        RULES=[('applicate', ['POST'], r'^/guests/applicate/', 1, 60, 'ip')]))
    def test_disabled_flag_switches_everything_off(self):
        with override_settings(RATELIMIT=ratelimit_config(
                ENABLED=False, RULES=[('applicate', ['POST'], r'^/guests/applicate/', 1, 60, 'ip')])):
            codes = [self.client.post('/guests/applicate/', {}).status_code for _ in range(3)]
        self.assertNotIn(429, codes)

    @override_settings(RATELIMIT=ratelimit_config(
        TRUSTED_PROXY_COUNT=0, RULES=[('applicate', ['POST'], r'^/guests/applicate/', 1, 60, 'ip')]))
    def test_unconfigured_proxy_does_not_lock_everyone_out(self):
        # X-Forwarded-For vorhanden, aber kein Proxy konfiguriert: alle teilen sich die Proxy-Adresse
        codes = [
            self.client.post('/guests/applicate/', {}, HTTP_X_FORWARDED_FOR=f'203.0.113.{i}').status_code
            for i in range(5)
        ]
        self.assertNotIn(429, codes)

    @override_settings(RATELIMIT=ratelimit_config(
        TRUSTED_PROXY_COUNT=2, RULES=[('applicate', ['POST'], r'^/guests/applicate/', 1, 60, 'ip')]))
    def test_clients_behind_trusted_proxies_are_counted_separately(self):
        def post(forwarded):
            return self.client.post('/guests/applicate/', {}, HTTP_X_FORWARDED_FOR=forwarded).status_code

        self.assertEqual(post('198.51.100.1, 10.0.0.1'), 200)
        self.assertEqual(post('198.51.100.1, 10.0.0.1'), 429)
        self.assertEqual(post('198.51.100.2, 10.0.0.1'), 200)  # anderer Client, gleicher Load Balancer
        # Vom Client vorangestellte Adressen ändern den Schlüssel nicht
        self.assertEqual(post('6.6.6.6, 198.51.100.1, 10.0.0.1'), 429)

    def test_client_ip_resolution(self):
        def ip(**meta):
            return client_ip(self.factory.get('/', **meta))

        with override_settings(RATELIMIT=ratelimit_config(TRUSTED_PROXY_COUNT=2)):
            self.assertEqual(ip(REMOTE_ADDR='10.0.0.2', HTTP_X_FORWARDED_FOR='1.1.1.1, 10.0.0.1'), '1.1.1.1')
            # Direktzugriff am Load Balancer vorbei: letzter Eintrag hat nginx selbst gesetzt
            self.assertEqual(ip(REMOTE_ADDR='10.0.0.2', HTTP_X_FORWARDED_FOR='203.0.113.9'), '203.0.113.9')
            self.assertEqual(ip(REMOTE_ADDR='192.0.2.5'), '192.0.2.5')
            self.assertEqual(ip(REMOTE_ADDR='2001:db8::1'), ip(REMOTE_ADDR='2001:db8::ffff'))  # gleiches /64
            self.assertEqual(ip(REMOTE_ADDR='::ffff:192.0.2.7'), '192.0.2.7')
            self.assertIsNone(ip(REMOTE_ADDR='kein-ip'))
        with override_settings(RATELIMIT=ratelimit_config(TRUSTED_PROXY_COUNT=0)):
            self.assertIsNone(ip(REMOTE_ADDR='10.0.0.2', HTTP_X_FORWARDED_FOR='1.1.1.1'))
            self.assertEqual(ip(REMOTE_ADDR='192.0.2.5'), '192.0.2.5')
