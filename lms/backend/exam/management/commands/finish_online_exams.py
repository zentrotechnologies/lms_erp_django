from django.core.management.base import BaseCommand
from django.utils import timezone

from exam.models import OnlineAttempt
from exam.online import expire


class Command(BaseCommand):
    help = "Grade expired attempts even when students have closed the exam page."

    def handle(self, **options):
        expire(OnlineAttempt.objects.all(), timezone.now())
