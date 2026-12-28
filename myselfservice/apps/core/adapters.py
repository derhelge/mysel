from allauth.account.adapter import DefaultAccountAdapter
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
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
        
        count = 0
        # Einzeln speichern statt QuerySet.update(), damit die Zuordnung im Audit-Log landet
        for guest in pending_guests:
            guest.owner = user
            guest.temp_owner_email = None
            guest.save()
            count += 1
        if count:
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
            username = sociallogin.user.username.lower()

            logger.debug(f"Processing login for provider: {provider_id}")
            logger.debug(f"Extra data from social login: {extra_data}")

            # Der Benutzername vom IdP (inkl. Domain, z. B. für den eduroam-Realm) ist die
            # Identität: Ein vorhandener Benutzer wird wiederverwendet, nie umbenannt oder
            # dupliziert. Lokal anlegen kann ihn niemand (ClosedSignupAccountAdapter).
            target = None
            if sociallogin.is_existing:
                target = sociallogin.user
            elif username:
                target = User.objects.filter(username=username).first()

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

            # User erst speichern
            sociallogin.user.save()

        except Exception as e:
            logger.error(f"Error in pre_social_login: {str(e)}", exc_info=True)

        # Bewusst außerhalb des try: Schlägt der Rechteabgleich fehl, darf der Login nicht
        # mit veralteten Rechten weiterlaufen.
        roles = self._get_roles_from_provider(
            sociallogin.account.extra_data, sociallogin.account.provider
        )
        logger.debug(f"Found client roles: {roles}")
        self._sync_permissions(sociallogin.user, roles)

        # Verknüpfe pending Gast-Accounts beim Login
        link_pending_guest_accounts(sociallogin.user)
                
        return super().pre_social_login(request, sociallogin)

    def _sync_permissions(self, user, roles):
        """Setzt die über PERMISSION_MAPPING verwalteten Rechte exakt auf die Rollen des IdP."""
        # Ein einzelner Claim-Wert kommt je nach IdP als String statt als Liste
        if isinstance(roles, str):
            roles = [roles]
        role_map = {k.upper(): v for k, v in settings.PERMISSION_MAPPING.items()}
        granted = {role_map[role.upper()] for role in roles or [] if role.upper() in role_map}
        current = set(user.user_permissions.all())

        for name in sorted(set(role_map.values())):
            app_label, codename = name.split('.')
            try:
                permission = Permission.objects.get(codename=codename, content_type__app_label=app_label)
            except Permission.DoesNotExist:
                logger.warning(f"Permission {name} does not exist")
                continue
            if name in granted and permission not in current:
                user.user_permissions.add(permission)
                logger.info(f"Added permission '{name}' to user {user}")
            elif name not in granted and permission in current:
                user.user_permissions.remove(permission)
                logger.info(f"Removed permission '{name}' from user {user}")