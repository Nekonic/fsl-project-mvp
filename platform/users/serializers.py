from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers


class Credentials(serializers.Serializer):
    username = serializers.CharField(max_length=150)
    password = serializers.CharField(max_length=4096, trim_whitespace=False)
    turnstile = serializers.CharField(max_length=2048, required=False, default="", allow_blank=True,
                                      source="turnstile_token")


def new_username() -> serializers.RegexField:
    return serializers.RegexField(r"^[\w.@+-]+\Z", max_length=150)


class SignUp(Credentials):
    email = serializers.EmailField(max_length=254)
    username = new_username()


class NewAccount(serializers.Serializer):
    username = new_username()


class SignUpSettings(serializers.Serializer):
    turnstile_site_key = serializers.CharField(allow_blank=True)


class SignedUp(serializers.Serializer):
    user = serializers.CharField(source="username")
    approved = serializers.BooleanField(source="is_active")


class CsrfIssued(serializers.Serializer):
    ok = serializers.BooleanField()


class Me(serializers.Serializer):
    user = serializers.CharField(source="username")
    is_staff = serializers.BooleanField()
    approved = serializers.BooleanField(source="is_active")
    must_change_password = serializers.BooleanField()
    pending_accounts = serializers.IntegerField(allow_null=True)


class PasswordChange(serializers.Serializer):
    current_password = serializers.CharField(max_length=4096, trim_whitespace=False)
    new_password = serializers.CharField(max_length=4096, trim_whitespace=False)


class PasswordReset(serializers.Serializer):
    username = serializers.CharField()
    temporary_password = serializers.CharField()


class AccountName(serializers.Serializer):
    username = serializers.CharField()


class Account(serializers.Serializer):
    username = serializers.CharField()
    email = serializers.CharField()
    approved = serializers.BooleanField(source="is_active")
    disabled = serializers.SerializerMethodField()
    is_staff = serializers.BooleanField()
    joined = serializers.DateTimeField(source="date_joined")

    @extend_schema_field(serializers.BooleanField())
    def get_disabled(self, account) -> bool:
        return hasattr(account, "disabled_account")


class Block(serializers.Serializer):
    id = serializers.IntegerField()
    kind = serializers.ChoiceField(choices=["address"])
    value = serializers.CharField()
    username = serializers.CharField()
    reason = serializers.CharField()
    failures = serializers.IntegerField()
    created = serializers.DateTimeField()
    until = serializers.DateTimeField()

