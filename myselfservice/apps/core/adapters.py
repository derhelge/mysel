from allauth.account.adapter import DefaultAccountAdapter, get_adapter
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from allauth.socialaccount.models import SocialAccount
from django.contrib.auth.models import Permission, User
from django.conf import settings
import logging

logger = logging.getLogger(__name__)

def link_pending_guest_accounts(user):
    """
    Verknüpft pending Gast-Accounts mit dem User, wenn temp_owner_email übereinstimmt
    """
    try:
        from apps.guests.models import GuestAccount
        pending_guests = GuestAccount.objects.filter(
            temp_owner_email=user.email,
            owner__isnull=True,
            status=GuestAccount.Status.PENDING
        )
        
        count = pending_guests.count()
        if count > 0:
            pending_guests.update(owner=user, temp_owner_email=None)
            logger.info(f"Linked {count} pending guest account(s) to user {user.email}")
    except Exception as e:
        logger.error(f"Error linking pending guest accounts for {user.email}: {str(e)}", exc_info=True)

class ClosedSignupAccountAdapter(DefaultAccountAdapter):
    """Konten entstehen ausschließlich über SSO; lokale Selbstregistrierung ist gesperrt."""

    def is_open_for_signup(self, request):
        return False


class CustomSocialAccountAdapter(DefaultSocialAccountAdapter):
    def is_open_for_signup(self, request, sociallogin):
        # Der Standard delegiert an den Account-Adapter und würde SSO-Erstlogins mit sperren.
        return True

    def _may_link_by_username(self, candidate, sociallogin):
        """
        Ein bestehender Benutzer wird nur über den Benutzernamen mit dem SSO-Konto
        verbunden, wenn er nicht lokal anmeldbar ist (SSO-/Import-Konto) und für denselben
        Provider noch an keine andere IdP-Identität gebunden ist. Sonst könnte jemand einen
        Benutzernamen vorab lokal anlegen und so das Konto der Person übernehmen, die ihn
        später per SSO nutzt. Ein Providerwechsel (z. B. Keycloak -> Shibboleth) bleibt möglich.
        """
        # SSO- und Import-Konten haben ein leeres Passwortfeld. Django wertet '' als "usable",
        # obwohl sich damit niemand anmelden kann; ohne diese Ausnahme entstünde bei jedem
        # Login ein neuer Benutzer mit angehängter Ziffer.
        if candidate.password and candidate.has_usable_password():
            return False
        other_identity = SocialAccount.objects.filter(
            user=candidate, provider=sociallogin.account.provider
        ).exclude(uid=sociallogin.account.uid)
        return not other_identity.exists()

    def populate_user(self, request, sociallogin, data):
        user = super().populate_user(request, sociallogin, data)
        logger.debug(f"Populated user ({user}) with data: {data}")
        return user
            
    def _get_roles_from_provider(self, extra_data, provider_id):
        """
        Extrahiert Rollen basierend auf dem Provider
        """
        if provider_id == "keycloak":
            userinfo = extra_data.get('userinfo', {})
            resource_access = userinfo.get('resource_access', {})
            client_access = resource_access.get('django', {})
            return client_access.get('roles', [])
        elif provider_id == "shibboleth":
            userinfo = extra_data.get('userinfo', {})
            return userinfo.get('roles', [])
        return []

    def _get_user_info(self, extra_data, provider_id):
        """
        Extrahiert Benutzerinformationen basierend auf dem Provider
        """
        if provider_id in ["keycloak", "shibboleth"]:
            userinfo = extra_data.get('userinfo', {})
            email = userinfo.get('email', '')
            return {
                'first_name': userinfo.get('given_name', ''),
                'last_name': userinfo.get('family_name', ''),
                'email': email.lower() if email else '',
            }
        return {}

    def pre_social_login(self, request, sociallogin):
        try:
            extra_data = sociallogin.account.extra_data
            provider_id = sociallogin.account.provider
            if not sociallogin.user.username:
                # Ohne preferred_username-Claim würde sonst '' gespeichert und der nächste Login scheitern.
                sociallogin.user.username = sociallogin.user.email.split('@')[0]
            username = sociallogin.user.username.lower()

            logger.debug(f"Processing login for provider: {provider_id}")
            logger.debug(f"Extra data from social login: {extra_data}")

            target = None
            if sociallogin.is_existing:
                target = sociallogin.user
            elif username:
                candidate = User.objects.filter(username=username).first()
                if candidate and self._may_link_by_username(candidate, sociallogin):
                    target = candidate
                elif candidate:
                    logger.warning(
                        f"Refusing to link SSO identity to existing user '{username}' "
                        "(local password or other identity bound)"
                    )
                    sociallogin.user.username = get_adapter(request).generate_unique_username([username])

            if target:
                # Benutzerinformationen basierend auf Provider abrufen und aktualisieren
                user_info = self._get_user_info(extra_data, provider_id)
                for key, value in user_info.items():
                    setattr(target, key, value)
                target.save()
                logger.debug(f"Updated existing user data for {target.username}")

                if not sociallogin.is_existing:
                    sociallogin.user = target
                    sociallogin.connect(request, target)

            # Rollen basierend auf Provider abrufen
            client_roles = self._get_roles_from_provider(extra_data, provider_id)
            logger.debug(f"Found client roles: {client_roles}")

            # User erst speichern
            sociallogin.user.save()

            # Berechtigungen zuweisen
            role_map_upper = {k.upper(): v for k, v in settings.PERMISSION_MAPPING.items()}
            logger.debug(f"Permission mapping: {role_map_upper}")
            
            for role_name in client_roles:
                if role_name.upper() in role_map_upper:
                    logger.debug(f"Mapping role '{role_name}' to permission '{role_map_upper[role_name.upper()]}'")
                    app_label, codename = role_map_upper[role_name.upper()].split('.')
                    try:
                        permission = Permission.objects.get(
                            codename=codename,
                            content_type__app_label=app_label
                        )
                        sociallogin.user.user_permissions.add(permission)
                        logger.debug(f"Added permission '{role_map_upper[role_name.upper()]}' to user {sociallogin.user}")
                    except Permission.DoesNotExist:
                        logger.warning(f"Permission {role_map_upper[role_name.upper()]} does not exist")

            # Verknüpfe pending Gast-Accounts beim Login
            link_pending_guest_accounts(sociallogin.user)

        except Exception as e:
            logger.error(f"Error in pre_social_login: {str(e)}", exc_info=True)
                
        return super().pre_social_login(request, sociallogin)