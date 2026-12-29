import sys

from django.core.management.base import BaseCommand, CommandError
from postup.models import User, SecondFactor, AccessEvent
from postup.security import invite, privileged


class Command(BaseCommand):
    help = "Print a short-lived enrollment grant in a private interactive terminal."

    def add_arguments(self, parser):
        parser.add_argument("user_id", type=int)

    def handle(self, *args, **options):
        user = User.objects.filter(pk=options["user_id"], is_active=True).first()
        if not user or not privileged(user) or SecondFactor.objects.filter(user=user).exists():
            raise CommandError("Active unenrolled teacher or administrator required")
        if not sys.stdout.isatty():
            raise CommandError("Private interactive terminal required. Never issue grants to logs.")
        AccessEvent.objects.create(action="operator_invite", target=str(user.pk), status=200)
        self.stdout.write(invite(user))
