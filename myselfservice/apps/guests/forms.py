import re
from datetime import timedelta

from django import forms
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from .models import GuestAccount
from friendly_captcha.fields import FrcCaptchaField
from apps.core.utils import MultiSourceValidator

# Zeichen wie * ( ) " ' \ | & = sind in gültigen E-Mail-Adressen formal erlaubt, werden aber in
# LDAP-Filtern und Benutzernamen nie benötigt und für Injection-Versuche missbraucht.
PLAIN_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")


def validate_plain_email(value):
    if not PLAIN_EMAIL.fullmatch(value):
        raise forms.ValidationError("Die E-Mail-Adresse enthält ungültige Zeichen.")
    return value


class GuestForm(forms.ModelForm):

    class Meta:
        model = GuestAccount
        fields = ['name', 'username', 'message', 'duration']
        widgets = {
            'message': forms.Textarea(attrs={'rows': 1})
        }
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['username'].label = "E-Mail Adresse des Gastes (wird zu Username)"

    def clean_username(self):
        return validate_plain_email(self.cleaned_data['username'].lower())

class GuestApplicationForm(GuestForm):
    owner_email = forms.EmailField(label="E-Mail-Adresse Ihres Gastgebers")
    captcha = FrcCaptchaField()
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['name'].label = "Ihr Name"
        self.fields['username'].label = "Ihre E-Mail Adresse"
        self.fields['message'].label = "Mitteilung an den Gastgeber"
 
    def clean_owner_email(self):
        email = validate_plain_email(self.cleaned_data['owner_email'].lower())
        backend = MultiSourceValidator()
        if not backend.validate_email(email=email):
            raise forms.ValidationError("E-Mail Adresse wurde nicht gefunden")
        return email

    def clean(self):
        cleaned_data = super().clean()
        owner_email = cleaned_data.get('owner_email')
        if owner_email:
            guest_settings = settings.GUEST_SETTINGS
            recent = GuestAccount.objects.filter(
                status=GuestAccount.Status.PENDING,
                created_at__gte=timezone.now() - timedelta(hours=1),
            )
            per_host = recent.filter(
                Q(temp_owner_email__iexact=owner_email) | Q(owner__email__iexact=owner_email)
            ).count()
            if (
                per_host >= guest_settings.get('LIMIT_APPLICATIONS_PER_HOST_HOUR', 5)
                or recent.count() >= guest_settings.get('LIMIT_APPLICATIONS_GLOBAL_HOUR', 100)
            ):
                raise forms.ValidationError(
                    "Zu viele offene Anträge. Bitte versuchen Sie es später erneut."
                )
        return cleaned_data
