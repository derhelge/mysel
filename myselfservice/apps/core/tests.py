from django.conf import settings
from django.core.cache import cache
from django.test import TestCase, RequestFactory, override_settings
from django.contrib.auth import get_user_model
from allauth.socialaccount.models import SocialAccount, SocialLogin

from apps.core.adapters import CustomSocialAccountAdapter
from apps.core.ratelimit import client_ip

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


class SignupAndAccountLinkingSecurityTest(TestCase):
    """Lokale Selbstregistrierung gesperrt; keine Konto-Übernahme über vorab angelegte Benutzernamen."""

    def setUp(self):
        self.factory = RequestFactory()
        self.adapter = CustomSocialAccountAdapter()

    def _sociallogin(self, username, uid, provider='keycloak', roles=()):
        user = User(username=username, email=f'{username}@thga.de')
        account = SocialAccount(
            provider=provider, uid=uid,
            extra_data={'userinfo': {
                'email': f'{username}@thga.de', 'given_name': 'Max', 'family_name': 'Mustermann',
                'resource_access': {'django': {'roles': list(roles)}},
            }},
        )
        return SocialLogin(user=user, account=account)

    def test_local_signup_is_closed(self):
        response = self.client.post('/accounts/signup/', {
            'username': 'selfregistered', 'email': 'x@example.org',
            'password1': 'Zx9!probe-Passw0rd-long', 'password2': 'Zx9!probe-Passw0rd-long',
        })
        self.assertFalse(User.objects.filter(username='selfregistered').exists())
        self.assertNotEqual(response.status_code, 302)

    def test_social_signup_stays_open(self):
        self.assertTrue(self.adapter.is_open_for_signup(self.factory.get('/'), self._sociallogin('neu', 'u-1')))

    def test_missing_username_claim_is_derived_from_email(self):
        for local_part in ('anna.a', 'bob.b'):
            sociallogin = SocialLogin(
                user=User(username='', email=f'{local_part}@thga.de'),
                account=SocialAccount(provider='shibboleth', uid=local_part, extra_data={'userinfo': {}}),
            )
            self.adapter.pre_social_login(self.factory.get('/'), sociallogin)
            self.assertEqual(sociallogin.user.username, local_part)
        self.assertEqual(User.objects.count(), 2)

    def test_preregistered_local_user_is_not_taken_over(self):
        attacker = User.objects.create_user('max.mustermann', email='angreifer@example.org', password='Angreifer-1!')
        sociallogin = self._sociallogin('max.mustermann', 'legit-1', roles=['B_MYSEL_GUEST_ACCESS'])
        self.adapter.pre_social_login(self.factory.get('/'), sociallogin)

        self.assertFalse(SocialAccount.objects.filter(user=attacker).exists())
        self.assertFalse(attacker.user_permissions.exists())
        self.assertNotEqual(sociallogin.user.username, 'max.mustermann')
        self.assertEqual(attacker.email, 'angreifer@example.org')

    def test_import_account_without_password_is_still_linked(self):
        imported = User.objects.create(username='max.mustermann')
        imported.set_unusable_password()
        imported.save()
        sociallogin = self._sociallogin('max.mustermann', 'legit-1')
        self.adapter.pre_social_login(self.factory.get('/'), sociallogin)

        self.assertEqual(sociallogin.user.pk, imported.pk)
        self.assertTrue(SocialAccount.objects.filter(user=imported, uid='legit-1').exists())

    def test_sso_account_with_empty_password_is_linked(self):
        # So liegen SSO- und Import-Konten tatsächlich in der DB: leeres Passwortfeld, kein "!…".
        existing = User.objects.create(username='max.mustermann')
        sociallogin = self._sociallogin('max.mustermann', 'legit-1')
        self.adapter.pre_social_login(self.factory.get('/'), sociallogin)

        self.assertEqual(sociallogin.user.pk, existing.pk)
        self.assertEqual(User.objects.count(), 1)
        self.assertTrue(SocialAccount.objects.filter(user=existing, uid='legit-1').exists())

    def test_same_username_from_other_identity_is_not_linked(self):
        first = User.objects.create(username='max.mustermann')
        first.set_unusable_password()
        first.save()
        SocialAccount.objects.create(user=first, provider='keycloak', uid='person-a')
        sociallogin = self._sociallogin('max.mustermann', 'person-b')
        self.adapter.pre_social_login(self.factory.get('/'), sociallogin)

        self.assertNotEqual(sociallogin.user.pk, first.pk)
        self.assertFalse(SocialAccount.objects.filter(user=first, uid='person-b').exists())

    def test_provider_switch_keeps_account(self):
        user = User.objects.create(username='max.mustermann')
        user.set_unusable_password()
        user.save()
        SocialAccount.objects.create(user=user, provider='keycloak', uid='kc-1')
        sociallogin = self._sociallogin('max.mustermann', 'shib-1', provider='shibboleth')
        self.adapter.pre_social_login(self.factory.get('/'), sociallogin)

        self.assertEqual(sociallogin.user.pk, user.pk)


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
