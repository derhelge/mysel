from django.test import TestCase, RequestFactory
from django.contrib.auth import get_user_model
from allauth.socialaccount.models import SocialAccount, SocialLogin

from apps.core.adapters import CustomSocialAccountAdapter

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
