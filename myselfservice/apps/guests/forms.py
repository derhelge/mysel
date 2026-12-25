import re
from datetime import timedelta

from django import forms
from django.conf import settings
from django.core.validators import MaxLengthValidator
from django.db.models import Q
from django.utils import timezone

from .models import GuestAccount
from friendly_captcha.fields import FrcCaptchaField
from apps.core.utils import MultiSourceValidator

# Zeichen wie * ( ) " ' \ | & = sind in gültigen E-Mail-Adressen formal erlaubt, werden aber in
# LDAP-Filtern und Benutzernamen nie benötigt und für Injection-Versuche missbraucht.
PLAIN_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
# Was Mailprogramme als Link darstellen: Schema, www. oder name.tld
LINK_LIKE = re.compile(r"://|(?i:www\.)|[\w-]\.(?:[a-z]{2,}|[A-Z]{2,})\b")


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
        # Name und Mitteilung stammen von Unbekannten und werden per Mail verschickt
        for field, max_length in (('name', 100), ('message', 500)):
            self.fields[field].max_length = max_length
            self.fields[field].validators.append(MaxLengthValidator(max_length))
            self.fields[field].widget.attrs['maxlength'] = max_length

    def clean_name(self):
        name = self.cleaned_data['name']
        if LINK_LIKE.search(name):
            raise forms.ValidationError("Der Name darf keine Internetadressen enthalten.")
        return name

    def clean_owner_email(self):
        return validate_plain_email(self.cleaned_data['owner_email'].lower())

    def validate_unique(self):
        # Keine Meldung "existiert bereits": Sie verrät bestehende Zugänge und über einen
        # zweiten Antrag auch, ob der Gastgeber bekannt ist. Die View verwirft das Duplikat.
        pass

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
        # Adressverzeichnisse erst abfragen, wenn alles andere (auch das Captcha) gültig ist.
        # Das Ergebnis wird dem Antragsteller nicht gezeigt.
        if owner_email and not self.errors:
            cleaned_data['host_known'] = MultiSourceValidator().validate_email(email=owner_email)
        return cleaned_data
