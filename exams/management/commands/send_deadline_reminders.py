from django.core.management.base import BaseCommand
from exams.notifications import send_deadline_reminders


class Command(BaseCommand):
    help = 'Remind students about exams that close soon.'

    def add_arguments(self, parser):
        parser.add_argument('--hours', type=int, default=24)

    def handle(self, *args, **options):
        count = send_deadline_reminders(options['hours'])
        self.stdout.write(self.style.SUCCESS(f'{count} reminder(s) sent.'))