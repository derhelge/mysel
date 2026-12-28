# config/settings.py
import environ
import sys

from pathlib import Path

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))

# Environment variables
env = environ.Env(DEBUG=(bool, False))

SECRET_KEY = env('SECRET_KEY')
DEBUG = env('DEBUG')
OIDC_SECRET = env('DJANGO_OIDC_SECRET')
SHIBBOLETH_CLIENT_ID = env('SHIBBOLETH_CLIENT_ID')
SHIBBOLETH_OIDC_SECRET = env('SHIBBOLETH_OIDC_SECRET')
SHIBBOLETH_SERVER_URL = env('SHIBBOLETH_SERVER_URL')

# django-friendly-captcha wertet jeden gesetzten Wert (auch False) als Mock und prüft dann nicht.
# Das Setting darf deshalb nur existieren, wenn wirklich gemockt werden soll.
if env.bool('FRC_CAPTCHA_MOCKED_VALUE', default=DEBUG):
    FRC_CAPTCHA_MOCKED_VALUE = True

FRC_CAPTCHA_SECRET = env('FRC_CAPTCHA_SECRET')
FRC_CAPTCHA_SITE_KEY = env('FRC_CAPTCHA_SITE_KEY')

POSTGRES_REPLICATION_USER = env('POSTGRES_REPLICATION_USER')

ALLOWED_HOSTS = env.list('ALLOWED_HOSTS', default=['localhost','127.0.0.1','myselfservice'])
CSRF_TRUSTED_ORIGINS = env.list('CSRF_TRUSTED_ORIGINS', default=['http://127.0.0.1','http://myselfservice'])

BASE_URL = env('BASE_URL', default='http://myselfservice:8000')
# Application definition

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    'django.contrib.sites',
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    'allauth',
    'allauth.account',
    'allauth.socialaccount',
    'allauth.socialaccount.providers.openid_connect',
    "crispy_forms",
    "crispy_bootstrap5",
    "friendly_captcha",
    "auditlog",
]

INSTALLED_APPS += [
    'apps.core.apps.CoreConfig',
    'apps.guests.apps.GuestsConfig',
    'apps.eduroam.apps.EduroamConfig',
    'apps.events.apps.EventsConfig',
    'apps.emaildevice.apps.EmailDeviceConfig',
    'apps.iotdevices.apps.IotdevicesConfig',
    'apps.fwconfig.apps.FwconfigConfig',
    'apps.vlanoverride.apps.VlanoverrideConfig',
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.core.audit.AuditMiddleware",
    "apps.core.ratelimit.RateLimitMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    'allauth.account.middleware.AccountMiddleware',
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / 'templates'],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.navigation_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


# Database
# https://docs.djangoproject.com/en/4.2/ref/settings/#databases

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql_psycopg2',
        'NAME': env('POSTGRES_DJANGO_DB'),
        'USER': env('POSTGRES_DJANGO_USER'),
        'PASSWORD': env('POSTGRES_DJANGO_PASSWORD'),
        'HOST': 'postgres',
        'PORT': '5432',
        'TEST': {
            'NAME': 'test_django',
        },
    }    
}

AUTHENTICATION_BACKENDS = [
    #'django.contrib.auth.backends.ModelBackend',
    'allauth.account.auth_backends.AuthenticationBackend',
]

SSO_PROVIDER = env('SSO_PROVIDER', default='keycloak')

ACCOUNT_DEFAULT_HTTP_PROTOCOL = "http" if env('SSO_PROVIDER') == 'keycloak' else "https"

ACCOUNT_ADAPTER = 'apps.core.adapters.ClosedSignupAccountAdapter'
# Anmeldung ausschließlich per OIDC: keine lokalen Passwort-, Reset- oder E-Mail-Seiten.
SOCIALACCOUNT_ONLY = True
ACCOUNT_EMAIL_VERIFICATION = 'none'
SOCIALACCOUNT_AUTO_SIGNUP = True
# Sonst zeigt allauth bei bereits vergebener E-Mail das Registrierungsformular statt das Konto anzulegen.
ACCOUNT_UNIQUE_EMAIL = False
SOCIALACCOUNT_LOGIN_ON_GET=True
SOCIALACCOUNT_LOGOUT_ON_GET = True

OIDC_BASE_CONFIG = {
    'VERIFIED_EMAIL': False,
}

PROVIDER_CONFIGS = {
    'keycloak':{
        "provider_id": "keycloak",
        "name": "SSO",
        "client_id": "django",
        "secret": OIDC_SECRET,
        "settings": {
            "server_url": "http://keycloak:8080/realms/example/.well-known/openid-configuration",
            "scope": ['openid', 'profile', 'email', 'roles'],
        },
    },
    'shibboleth': {
        "provider_id": "shibboleth",
        "name": "SSO",
        "client_id": SHIBBOLETH_CLIENT_ID,
        "secret": SHIBBOLETH_OIDC_SECRET,
        "settings": {
            "server_url": SHIBBOLETH_SERVER_URL,
            "scope": ['openid', 'profile', 'email', 'roles'],
        },
    }
}

SOCIALACCOUNT_PROVIDERS = {
    "openid_connect": {
        **OIDC_BASE_CONFIG,
        "APPS": [PROVIDER_CONFIGS[SSO_PROVIDER]]
    }
}

CUSTOM_LOGOUT_OIDC = env('CUSTOM_LOGOUT_OIDC', default='http://keycloak:8080/realms/example/protocol/openid-connect/logout')

SOCIALACCOUNT_ADAPTER = 'apps.core.adapters.CustomSocialAccountAdapter'

# Password validation
# https://docs.djangoproject.com/en/4.2/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


# Internationalization
# https://docs.djangoproject.com/en/4.2/topics/i18n/

LANGUAGE_CODE = 'de'
TIME_ZONE = 'Europe/Berlin'
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/4.2/howto/static-files/

STATIC_URL = 'static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_ROOT = BASE_DIR / 'media'
MEDIA_URL = '/media/'

# Default primary key field type
# https://docs.djangoproject.com/en/4.2/ref/settings/#default-auto-field

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '{levelname} {asctime} {module} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
    },
    'loggers': {
        '': {  # Root logger
            'handlers': ['console'],
            'level': 'DEBUG' if DEBUG else 'INFO',
        },
        'audit': {'level': 'INFO'},  # Anmeldungen, auch wenn das Root-Level höher steht
    },
}

# Audit-Log (django-auditlog); Aufbewahrung: manage.py auditlogflush --before-date JJJJ-MM-TT
AUDITLOG_MASK_CALLABLE = 'apps.core.audit.mask_all'
AUDITLOG_USE_BASE_MANAGER = True

# Crispy Forms
CRISPY_TEMPLATE_PACK = 'bootstrap5'
CRISPY_ALLOWED_TEMPLATE_PACKS = "bootstrap5"

EMAIL_BACKEND = env('EMAIL_BACKEND', default='django.core.mail.backends.console.EmailBackend')
EMAIL_HOST = env('EMAIL_HOST', default='localhost')
DEFAULT_FROM_EMAIL = env('DEFAULT_FROM_EMAIL', default='noreply@example.com')


LOGIN_URL = f'/accounts/oidc/{SSO_PROVIDER}/login/'
LOGIN_REDIRECT_URL = 'core:home' 
ACCOUNT_LOGOUT_REDIRECT_URL = 'core:home'

# AllAuth Settings

SITE_ID = 1

#############################
# Guest settings
############################
WLAN_LOGIN_URL = env('WLAN_LOGIN_URL')  # Anpassen an tatsächliche URL

##############
# LDAP Lookup (Falls Gastgeber noch keinen Account hat)
##############
LOOKUP_LDAP_SERVERS = [
    {
        'uri': env('LDAP_MAIL_SERVER_URI'),
        'bind_dn': env('LDAP_MAIL_BIND_DN'),
        'bind_pw': env('LDAP_MAIL_BIND_PASSWORD'),
        'base_dn': env('LDAP_LOOKUP_BASE_DN', default='dc=example,dc=org'),
        'filter': '(mail={email})',
        'mail_attr': 'mail'
    },
#     {
#         'uri': 'ldap://server2:389',
#         'bind_dn': 'cn=reader,ou=users,dc=example2,dc=com', 
#         'bind_pw': 'secret2',
#         'base_dn': 'ou=users,dc=example2,dc=com',
#         'filter': '(userPrincipalName={email})',
#         'mail_attr': 'userPrincipalName'
#     }
]
LOOKUP_EMAIL_FILE_CONFIG = {
    'file_path': BASE_DIR / "lookup_email.txt"
}
LOOKUP_DJANGO_USERS = True


GUEST_SETTINGS = {
    'LIMIT_ACTIVE_GUESTS': 5,  # Maximum number of active guests per owner
    'LIMIT_EXTEND_GUEST': 3,    # Maximum number of extensions per guest
    'LIMIT_APPLICATIONS_PER_HOST_HOUR': 5,   # Offene Anträge pro Gastgeber-Adresse und Stunde
    'LIMIT_APPLICATIONS_GLOBAL_HOUR': 100,   # Offene Anträge insgesamt pro Stunde
}

#############################
# Rate-Limits (apps/core/ratelimit.py)
############################
# Anzahl der vertrauenswürdigen Proxys, die X-Forwarded-For anhängen (nginx + Load Balancer = 2, wenn der
# Load Balancer die Client-IP setzt). Bei 0 und vorhandenem X-Forwarded-For bleiben IP-Limits aus, weil
# sonst alle Nutzer dieselbe Proxy-Adresse hätten. Ein falscher Wert führt bei allauth-Login/Passwort-Reset
# zu Fehlern, deshalb zuerst in Staging prüfen.
TRUSTED_PROXY_COUNT = env.int('TRUSTED_PROXY_COUNT', default=0)
ALLAUTH_TRUSTED_PROXY_COUNT = TRUSTED_PROXY_COUNT

# Standard-Cache gilt je Prozess; für gemeinsame Zähler z. B. CACHE_URL=dbcache://ratelimit_cache
# (danach einmalig `manage.py createcachetable`) oder Redis setzen.
CACHES = {'default': env.cache('CACHE_URL', default='locmemcache://')}

RATELIMIT = {
    'ENABLED': env.bool('RATELIMIT_ENABLED', default=True),
    'MODE': env('RATELIMIT_MODE', default='enforce'),  # 'log': nur protokollieren, nicht blockieren
    'TRUSTED_PROXY_COUNT': TRUSTED_PROXY_COUNT,
    'EXEMPT_PREFIXES': ['/static/', '/media/'],
    # (Name, Methoden oder None, Pfad-Regex, Anzahl, Fenster in Sekunden, Schlüssel: 'ip' | 'actor')
    # 'actor' ist der angemeldete Benutzer, sonst die IP.
    'RULES': [
        ('login', ['POST'], r'^/(admin|accounts)/login/', 10, 300, 'ip'),
        ('applicate', ['POST'], r'^/guests/applicate/', 5, 600, 'ip'),
        ('pdf', ['GET'], r'^/events/\d+/pdf/', 20, 60, 'actor'),
        ('write', ['POST', 'PUT', 'PATCH', 'DELETE'], r'', 30, 60, 'actor'),
        ('all', None, r'', 240, 60, 'actor'),
    ],
    # (Anzahl, Fenster in Sekunden): so viele 4xx/5xx-Antworten, danach 429 bis zum Fensterende
    'ERROR_BUDGET': (30, 300),
}

PERMISSION_MAPPING = {
    env('PERMISSION_GROUP_GUEST_ACCESS', default='B_MYSEL_GUEST_ACCESS'): 'guests.sponsoring_access',
    env('PERMISSION_GROUP_EDUROAM_ACCESS', default='B_MYSEL_EDUROAM_ACCESS'): 'eduroam.eduroam_access',
    env('PERMISSION_GROUP_EVENTS_ACCESS', default='B_MYSEL_EVENTS_ACCESS'): 'events.events_access',
    env('PERMISSION_GROUP_EMAILDEVICE_ACCESS', default='B_MYSEL_EMAILDEVICE_ACCESS'): 'emaildevice.emaildevice_access',
    env('PERMISSION_GROUP_IOTDEVICE_ACCESS', default='B_MYSEL_IOTDEVICE_ACCESS'): 'iotdevices.iotdevice_access',
    env('PERMISSION_GROUP_FWCONFIG_ACCESS', default='B_MYSEL_FWCONFIG_ACCESS'): 'fwconfig.fwconfig_access',
}

#############################
# App settings
############################
EDUROAM_SETTINGS = {
    'MAX_ACCOUNTS': 5,  # Maximum number of active accounts per user
    'REALM': 'thga.de',  # Default realm
}

EVENT_SETTINGS = {
    'MAX_ACCOUNTS' : 200,
}

EMAILDEVICE_SETTINGS = {
    'MAX_ACCOUNTS': 5,  # Maximum number of active accounts per user
    'REALM': 'stud.thga.de',  # Default realm
    'PASSWORD_LENGTH': 12,
    'DEACTIVATE_LDAP_LOGIN_AFTER_CREATE': True
}

IOTDEVICE_SETTINGS = {
    'MAX_ACCOUNTS': 20,  # Maximum number of active accounts per user
}

LDAP_MAIL_LOGIN_CONFIG = {
    'SERVER_URI': env('LDAP_MAIL_SERVER_URI'),
    'BIND_DN': env('LDAP_MAIL_BIND_DN'),
    'BIND_PASSWORD': env('LDAP_MAIL_BIND_PASSWORD'),
    'USER_BASE_DN': env('LDAP_MAIL_USER_BASE_DN'),
    'GROUP_BASE_DN': env('LDAP_MAIL_GROUP_BASE_DN', default='ou=groups,dc=example,dc=org'),
    'MAIL_LOGIN_DISABLED_GROUP': env('LDAP_MAIL_LOGIN_DISABLED_GROUP', default='B_MAIL_LOGIN_N'),
    # 'attribute': Sperre über mailLoginByLdap, 'group': über Mitgliedschaft in MAIL_LOGIN_DISABLED_GROUP
    'MODE': env('LDAP_MAIL_LOGIN_MODE', default='attribute'),
}

FIREWALL_API_KEY= env('FIREWALL_API_KEY', default='')
FIREWALL_API_SECRET= env('FIREWALL_API_SECRET', default='')
FIREWALL_REMOTE_URI= env('FIREWALL_REMOTE_URI', default='')

# Verwende Fake Firewall in DEV (kann über Umgebungsvariable überschrieben werden)
USE_FAKE_FIREWALL = env.bool('USE_FAKE_FIREWALL', default=DEBUG)