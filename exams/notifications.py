import logging
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.utils import timezone

from .models import Notification, Exam

logger = logging.getLogger(__name__)
User = get_user_model()


def notify(user, kind, message, exam=None, subject='Exam Portal'):
    """Save an in-app notification and also email it."""
    Notification.objects.create(user=user, kind=kind, message=message, exam=exam)
    if user.email:
        try:
            send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [user.email])
        except Exception:
            logger.exception('Could not send email to user %s', user.pk)   # never break the request


def _students_of(exam):
    return User.objects.filter(role='student', batches__in=exam.batches.all()).distinct()


def _fmt(dt):
    return timezone.localtime(dt).strftime('%d %b %Y, %I:%M %p')


def notify_new_exam(exam):
    msg = (f'New exam "{exam.title}" ({exam.subject.name}) is available. '
           f'Duration: {exam.duration_minutes} minutes. '
           f'Open from {_fmt(exam.start_time)} to {_fmt(exam.end_time)}.')
    for student in _students_of(exam):
        notify(student, Notification.Kind.NEW_EXAM, msg, exam, subject=f'New exam: {exam.title}')


def notify_result(attempt):
    exam = attempt.exam
    verdict = 'PASS' if attempt.passed else 'FAIL'
    msg = (f'Your result for "{exam.title}" is ready: {attempt.score} / {exam.total_marks} '
           f'({round(attempt.percentage, 1)}%) - {verdict}.')
    notify(attempt.student, Notification.Kind.RESULT, msg, exam, subject=f'Result: {exam.title}')


def send_deadline_reminders(hours=24):
    """Remind students who have not finished an exam that closes within `hours` hours."""
    now = timezone.now()
    exams = Exam.objects.filter(is_published=True, end_time__gt=now,
                                end_time__lte=now + timedelta(hours=hours))
    sent = 0
    for exam in exams:
        done = set(exam.attempts.filter(submitted_at__isnull=False).values_list('student_id', flat=True))
        reminded = set(Notification.objects.filter(exam=exam, kind=Notification.Kind.DEADLINE)
                       .values_list('user_id', flat=True))
        msg = (f'Reminder: the exam "{exam.title}" closes on {_fmt(exam.end_time)}. '
               'Please complete it before then.')
        for student in _students_of(exam):
            if student.id in done or student.id in reminded:    # no repeats
                continue
            notify(student, Notification.Kind.DEADLINE, msg, exam,
                   subject=f'Deadline reminder: {exam.title}')
            sent += 1
    return sent