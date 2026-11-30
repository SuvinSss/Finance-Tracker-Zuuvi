from contextlib import contextmanager
from contextvars import ContextVar

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models


_owner_id = ContextVar("finance_owner_id", default=None)


@contextmanager
def finance_owner(owner_id):
    token = _owner_id.set(owner_id)
    try:
        yield
    finally:
        _owner_id.reset(token)


def current_owner_id():
    owner_id = _owner_id.get()
    if owner_id is None:
        raise PermissionDenied("An account is required for finance records.")
    return owner_id


class OwnedManager(models.Manager):
    def get_queryset(self):
        queryset = super().get_queryset()
        owner_id = _owner_id.get()
        if owner_id is None:
            return queryset.none()
        return queryset.filter(**{self.model.owner_lookup: owner_id})


class OwnedRecord(models.Model):
    owner_lookup = "owner_id"
    objects = OwnedManager()

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        owner_id = current_owner_id()
        if self.owner_lookup == "owner_id":
            if self.owner_id not in (None, owner_id):
                raise PermissionDenied
            self.owner_id = owner_id
        if self.pk and type(self)._base_manager.filter(pk=self.pk).exists():
            if not type(self).objects.filter(pk=self.pk).exists():
                raise PermissionDenied
        for field in self._meta.fields:
            target = field.related_model
            if target and issubclass(target, OwnedRecord):
                related_id = getattr(self, field.attname)
                if related_id is not None and not target.objects.filter(pk=related_id).exists():
                    raise ValidationError({field.name: "Select a record owned by this account."})
        super().save(*args, **kwargs)


class AccountOwnedRecord(OwnedRecord):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)

    class Meta:
        abstract = True

    def clean_fields(self, exclude=None):
        if self.owner_id is None:
            self.owner_id = current_owner_id()
        super().clean_fields(exclude=exclude)

    def validate_constraints(self, exclude=None):
        super().validate_constraints(exclude=set(exclude or ()) - {"owner"})
