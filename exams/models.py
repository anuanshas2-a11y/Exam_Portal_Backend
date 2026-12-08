from django.db import models
from django.conf import settings
from django.db import models
from datetime import timedelta
from django.utils import timezone
from django.db.models import Q

class Subject(models.Model):
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)

    def __str__(self):
        return self.name


class Question(models.Model):
    class Difficulty(models.TextChoices):
        EASY = 'easy', 'Easy'
        MEDIUM = 'medium', 'Medium'
        HARD = 'hard', 'Hard'

    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name='questions')
    topic = models.CharField(max_length=100)
    text = models.TextField()
    difficulty = models.CharField(max_length=10, choices=Difficulty.choices, default=Difficulty.EASY)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='questions')
    is_ai_generated = models.BooleanField(default=False)
    is_approved = models.BooleanField(default=True)   # AI drafts will start as False (Step 7)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.text[:60]


class Choice(models.Model):
    question = models.ForeignKey(Question, on_delete=models.CASCADE, related_name='choices')
    text = models.CharField(max_length=300)
    is_correct = models.BooleanField(default=False)

    def __str__(self):
        return self.text

class Batch(models.Model):
    name = models.CharField(max_length=100, unique=True)
    students = models.ManyToManyField(
        settings.AUTH_USER_MODEL, related_name='batches', blank=True,
        limit_choices_to={'role': 'student'})

    def __str__(self):
        return self.name


class Exam(models.Model):
    title = models.CharField(max_length=200)
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name='exams')
    duration_minutes = models.PositiveIntegerField()
    marks_per_question = models.PositiveIntegerField(default=1)
    negative_marks = models.FloatField(default=0)          # e.g. 0.25 per wrong answer
    pass_percentage = models.PositiveIntegerField(default=40)
    start_time = models.DateTimeField()
    end_time = models.DateTimeField()
    is_published = models.BooleanField(default=False)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='exams')
    batches = models.ManyToManyField(Batch, related_name='exams', blank=True)
    questions = models.ManyToManyField(Question, related_name='exams', blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    @property
    def total_marks(self):
        return self.questions.count() * self.marks_per_question

    def __str__(self):
        return self.title

class Attempt(models.Model):
    exam = models.ForeignKey(Exam, on_delete=models.CASCADE, related_name='attempts')
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='attempts')
    started_at = models.DateTimeField(auto_now_add=True)
    submitted_at = models.DateTimeField(null=True, blank=True)

    
    score = models.FloatField(default=0)
    percentage = models.FloatField(default=0)
    correct_count = models.PositiveIntegerField(default=0)
    wrong_count = models.PositiveIntegerField(default=0)
    unanswered_count = models.PositiveIntegerField(default=0)
    passed = models.BooleanField(default=False)

    class Meta:
        unique_together = ('exam', 'student')

    @property
    def deadline(self):
        by_duration = self.started_at + timedelta(minutes=self.exam.duration_minutes)
        return min(by_duration, self.exam.end_time)

    @property
    def is_submitted(self):
        return self.submitted_at is not None

    def submit(self, when=None):
        self.submitted_at = when or timezone.now()
        self.grade()
        from .notifications import notify_result    
        notify_result(self)  

    def finalize_if_expired(self):
        """Auto-submit (and grade) when time is up."""
        if not self.is_submitted and timezone.now() >= self.deadline:
            self.submit(self.deadline)

    def grade(self):
        exam = self.exam
        chosen = {a.question_id: a.selected_choice
                  for a in self.answers.select_related('selected_choice')}
        question_ids = list(exam.questions.values_list('id', flat=True))

        correct = wrong = 0
        for qid in question_ids:
            choice = chosen.get(qid)
            if choice is None:
                continue
            if choice.is_correct:
                correct += 1
            else:
                wrong += 1

        self.correct_count = correct
        self.wrong_count = wrong
        self.unanswered_count = len(question_ids) - correct - wrong
        raw = correct * exam.marks_per_question - wrong * exam.negative_marks
        self.score = max(raw, 0)                      # score never goes below 0
        total = exam.total_marks
        self.percentage = (self.score / total * 100) if total else 0
        self.passed = self.percentage >= exam.pass_percentage
        self.save()

    def rank(self):
        """1 = best. Ties are broken by who submitted first."""
        better = Attempt.objects.filter(exam=self.exam, submitted_at__isnull=False).filter(
            Q(score__gt=self.score) |
            Q(score=self.score, submitted_at__lt=self.submitted_at)
        ).count()
        return better + 1

    def __str__(self):
        return f'{self.student} - {self.exam}'


class Answer(models.Model):
    attempt = models.ForeignKey(Attempt, on_delete=models.CASCADE, related_name='answers')
    question = models.ForeignKey(Question, on_delete=models.CASCADE)
    selected_choice = models.ForeignKey(Choice, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        unique_together = ('attempt', 'question')

class Notification(models.Model):
    class Kind(models.TextChoices):
        NEW_EXAM = 'new_exam', 'New exam'
        DEADLINE = 'deadline', 'Deadline reminder'
        RESULT = 'result', 'Result'

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notifications')
    kind = models.CharField(max_length=20, choices=Kind.choices)
    message = models.TextField()
    exam = models.ForeignKey(Exam, null=True, blank=True, on_delete=models.CASCADE, related_name='notifications')
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.user} - {self.kind}'