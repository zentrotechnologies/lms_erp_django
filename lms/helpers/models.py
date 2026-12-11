from django.db import models
import uuid
from .college_scope import CollegeManager, check_instance, check_write


class TrackingModel(models.Model):
    createdAt = models.DateTimeField(auto_now_add=True)
    updatedAt = models.DateTimeField(null=True)
    createdBy = models.CharField(max_length=255, null=True, blank=True)
    updatedBy = models.CharField(max_length=255, null=True, blank=True)
    isActive = models.BooleanField(default=True, blank=True, null=True)

    class Meta:
        abstract = True
        ordering = ('-createdAt',)
class CollegeRecord(TrackingModel):
    college_id = models.CharField(max_length=255, null=True, blank=True, db_index=True, editable=False)
    objects = CollegeManager()

    class Meta:
        abstract = True
        ordering = ("-createdAt",)

    def save(self, *args, **kwargs):
        check_instance(self)
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        check_instance(self)
        return super().delete(*args, **kwargs)


class OrganizationCatalogRecord(TrackingModel):
    org_shared = True
    objects = CollegeManager()

    class Meta:
        abstract = True
        ordering = ("-createdAt",)

    def save(self, *args, **kwargs):
        fields = {"og_code": self.og_code}
        check_write(type(self), fields, individual=True)
        self.og_code = fields["og_code"]
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        check_write(type(self), {})
        return super().delete(*args, **kwargs)
