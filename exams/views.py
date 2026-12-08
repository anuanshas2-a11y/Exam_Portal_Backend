import csv
import io
import random
import textwrap

from django.db import transaction
from django.utils import timezone
from rest_framework import viewsets, permissions
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from django.http import HttpResponse
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from rest_framework.views import APIView


from accounts.permissions import IsAdmin, IsAdminOrTeacher, IsStudent,IsAdmin
from .models import Subject, Question, Choice, Batch, Exam, Attempt, Answer,Notification
from .serializers import (SubjectSerializer, QuestionSerializer, BatchSerializer,ExamSerializer, StudentExamSerializer,GenerateQuestionsSerializer,NotificationSerializer)
from .ai import generate_mcqs, AIGenerationError
from .notifications import notify_new_exam
from django.contrib.auth import get_user_model
from accounts.permissions import IsAdmin


def build_attempt_payload(attempt):
    questions = list(attempt.exam.questions.prefetch_related('choices').order_by('id'))
    random.Random(attempt.id).shuffle(questions)         
    saved = {a.question_id: a.selected_choice_id for a in attempt.answers.all()}

    paper = []
    for q in questions:
        choices = list(q.choices.all().order_by('id'))
        random.Random(f'{attempt.id}-{q.id}').shuffle(choices)
        paper.append({
            'id': q.id,
            'text': q.text,
            'topic': q.topic,
            'choices': [{'id': c.id, 'text': c.text} for c in choices],
            'selected_choice': saved.get(q.id),
        })

    remaining = max(0, int((attempt.deadline - timezone.now()).total_seconds()))
    return {
        'attempt_id': attempt.id,
        'exam': attempt.exam.title,
        'started_at': attempt.started_at,
        'deadline': attempt.deadline,
        'seconds_remaining': remaining,
        'is_submitted': attempt.is_submitted,
        'questions': paper,
    }

def build_review(attempt):
    answered = {a.question_id: a.selected_choice
                for a in attempt.answers.select_related('selected_choice')}
    review = []
    for q in attempt.exam.questions.prefetch_related('choices').order_by('id'):
        correct = next((c for c in q.choices.all() if c.is_correct), None)
        chosen = answered.get(q.id)
        review.append({
            'question_id': q.id,
            'text': q.text,
            'topic': q.topic,
            'your_answer': chosen.text if chosen else None,
            'correct_answer': correct.text if correct else None,
            'status': 'unanswered' if chosen is None else ('correct' if chosen.is_correct else 'wrong'),
        })
    return review


def build_result(attempt):
    exam = attempt.exam
    return {
        'attempt_id': attempt.id,
        'exam': exam.title,
        'submitted_at': attempt.submitted_at,
        'score': attempt.score,
        'total_marks': exam.total_marks,
        'percentage': round(attempt.percentage, 2),
        'pass_percentage': exam.pass_percentage,
        'passed': attempt.passed,
        'rank': attempt.rank(),
        'correct': attempt.correct_count,
        'wrong': attempt.wrong_count,
        'unanswered': attempt.unanswered_count,
        'review': build_review(attempt),
    }


class SubjectViewSet(viewsets.ModelViewSet):
    queryset = Subject.objects.all()
    serializer_class = SubjectSerializer

    def get_permissions(self):
        if self.action in ('list', 'retrieve'):
            return [permissions.IsAuthenticated()]
        return [IsAdmin()]        


class QuestionViewSet(viewsets.ModelViewSet):
    serializer_class = QuestionSerializer
    permission_classes = [IsAdminOrTeacher]

    def get_queryset(self):
        user = self.request.user
        qs = Question.objects.select_related('subject').prefetch_related('choices')
        if user.role == 'teacher':
            qs = qs.filter(created_by=user)         
        p = self.request.query_params
        if p.get('subject'):
            qs = qs.filter(subject_id=p['subject'])
        if p.get('topic'):
            qs = qs.filter(topic__icontains=p['topic'])
        if p.get('difficulty'):
            qs = qs.filter(difficulty=p['difficulty'])
        if p.get('search'):
            qs = qs.filter(text__icontains=p['search'])
        if p.get('is_approved') in ('true', 'false'):
            qs = qs.filter(is_approved=(p['is_approved'] == 'true'))
        return qs.order_by('-created_at')

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @action(detail=False, methods=['post'], url_path='bulk-upload', parser_classes=[MultiPartParser])
    def bulk_upload(self, request):
        file = request.FILES.get('file')
        if not file:
            return Response({'error': 'Attach a CSV file in the "file" field.'}, status=400)

        reader = csv.DictReader(io.TextIOWrapper(file, encoding='utf-8-sig'))
        created, errors = 0, []
        for line_no, row in enumerate(reader, start=2):
            try:
                with transaction.atomic():
                    subject = Subject.objects.get(name__iexact=row['subject'].strip())
                    difficulty = row['difficulty'].strip().lower()
                    if difficulty not in Question.Difficulty.values:
                        raise ValueError('difficulty must be easy, medium or hard')
                    options = {'A': row['option_a'], 'B': row['option_b'],
                              'C': row['option_c'], 'D': row['option_d']}
                    correct = row['correct'].strip().upper()
                    if correct not in options:
                        raise ValueError('correct must be A, B, C or D')
                    q = Question.objects.create(
                        subject=subject, topic=row['topic'].strip(), text=row['text'].strip(),
                        difficulty=difficulty, created_by=request.user)
                    Choice.objects.bulk_create([
                        Choice(question=q, text=t.strip(), is_correct=(k == correct))
                        for k, t in options.items()])
                    created += 1
            except Exception as e:
                errors.append(f'Row {line_no}: {e}')
        return Response({'created': created, 'errors': errors})
    
    @action(detail=False, methods=['post'])
    def generate(self, request):
        s = GenerateQuestionsSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data

        try:
            drafts = generate_mcqs(d['topic'], d.get('source_text', ''), d['count'], d['difficulty'])
        except AIGenerationError as e:
            return Response({'error': str(e)}, status=502)
        if not drafts:
            return Response({'error': 'The AI returned no usable questions. Try again.'}, status=502)

        created = []
        with transaction.atomic():
            for g in drafts:
                q = Question.objects.create(
                    subject=d['subject'], topic=d['topic'], text=g.text.strip(),
                    difficulty=d['difficulty'], created_by=request.user,
                    is_ai_generated=True, is_approved=False)          # draft until a teacher approves
                Choice.objects.bulk_create([
                    Choice(question=q, text=c.text.strip(), is_correct=c.is_correct)
                    for c in g.choices])
                created.append(q)
        return Response(QuestionSerializer(created, many=True).data, status=201)

    @action(detail=True, methods=['post'])
    def approve(self, request, pk=None):
        question = self.get_object()
        question.is_approved = True
        question.save()
        return Response({'status': 'approved'})


class BatchViewSet(viewsets.ModelViewSet):
    queryset = Batch.objects.prefetch_related('students')
    serializer_class = BatchSerializer

    def get_permissions(self):
        if self.action in ('list', 'retrieve'):
            return [IsAdminOrTeacher()]
        return [IsAdmin()]                     


class ExamViewSet(viewsets.ModelViewSet):

    def get_permissions(self):
        if self.action in ('list', 'retrieve'):
            return [permissions.IsAuthenticated()]
        if self.action == 'start':
            return [IsStudent()]
        return [IsAdminOrTeacher()]
    
    def get_serializer_class(self):
        if self.request.user.role == 'student':
            return StudentExamSerializer
        return ExamSerializer

    def get_queryset(self):
        user = self.request.user
        qs = Exam.objects.select_related('subject').prefetch_related('batches', 'questions')
        if user.role == 'admin':
            return qs
        if user.role == 'teacher':
            return qs.filter(created_by=user)
        
        return qs.filter(is_published=True, batches__students=user).distinct()

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)

    @action(detail=True, methods=['post'], url_path='auto-select')
    def auto_select(self, request, pk=None):
        exam = self.get_object()
        try:
            count = int(request.data.get('count', 10))
        except (TypeError, ValueError):
            return Response({'error': 'count must be a number.'}, status=400)

        qs = Question.objects.filter(subject=exam.subject, is_approved=True)
        if request.user.role == 'teacher':
            qs = qs.filter(created_by=request.user)
        if request.data.get('topic'):
            qs = qs.filter(topic__icontains=request.data['topic'])
        if request.data.get('difficulty'):
            qs = qs.filter(difficulty=request.data['difficulty'])

        picked = list(qs.order_by('?')[:count])     
        if not picked:
            return Response({'error': 'No matching questions found.'}, status=400)
        exam.questions.add(*picked)
        return Response({'added': len(picked), 'total_questions': exam.questions.count()})

    @action(detail=True, methods=['post'])
    def publish(self, request, pk=None):
        exam = self.get_object()
        if exam.is_published:
            return Response({'status': 'already published'})
        if not exam.questions.exists():
            return Response({'error': 'Add questions before publishing.'}, status=400)
        if not exam.batches.exists():
            return Response({'error': 'Assign at least one batch before publishing.'}, status=400)
        exam.is_published = True
        exam.save()
        notify_new_exam(exam)
        return Response({'status': 'published'})

    @action(detail=True, methods=['post'])
    def unpublish(self, request, pk=None):
        exam = self.get_object()
        exam.is_published = False
        exam.save()
        return Response({'status': 'unpublished'})

    @action(detail=True, methods=['get'], url_path='rank-list')
    def rank_list(self, request, pk=None):
        exam = self.get_object()          # a teacher only reaches their own exams
        attempts = (exam.attempts.filter(submitted_at__isnull=False)
                    .select_related('student')
                    .order_by('-score', 'submitted_at'))
        results = [{
            'rank': i,
            'student': a.student.username,
            'score': a.score,
            'percentage': round(a.percentage, 2),
            'passed': a.passed,
            'submitted_at': a.submitted_at,
        } for i, a in enumerate(attempts, start=1)]
        return Response({'exam': exam.title, 'total_marks': exam.total_marks, 'results': results})

    @action(detail=True, methods=['post'])
    def start(self, request, pk=None):
        exam = self.get_object()     # a student only finds published exams assigned to their batch
        attempt = Attempt.objects.filter(exam=exam, student=request.user).first()
        created = False

        if attempt is None:
            now = timezone.now()
            if now < exam.start_time:
                return Response({'error': 'This exam has not started yet.'}, status=400)
            if now > exam.end_time:
                return Response({'error': 'This exam has ended.'}, status=400)
            attempt = Attempt.objects.create(exam=exam, student=request.user)
            created = True

        attempt.finalize_if_expired()
        if attempt.is_submitted:
            return Response({'error': 'You have already submitted this exam.'}, status=400)
        return Response(build_attempt_payload(attempt), status=201 if created else 200)

class AttemptViewSet(viewsets.GenericViewSet):
    permission_classes = [IsStudent]

    def get_queryset(self):
        return Attempt.objects.filter(student=self.request.user).select_related('exam')

    def list(self, request):
        data = []
        for a in self.get_queryset():
            a.finalize_if_expired()
            data.append({'attempt_id': a.id, 'exam': a.exam.title,
                         'started_at': a.started_at, 'is_submitted': a.is_submitted})
        return Response(data)

    def retrieve(self, request, pk=None):
        attempt = self.get_object()
        attempt.finalize_if_expired()
        return Response(build_attempt_payload(attempt))

    @action(detail=True, methods=['post'])
    def answer(self, request, pk=None):
        attempt = self.get_object()
        attempt.finalize_if_expired()
        if attempt.is_submitted:
            return Response({'error': 'This attempt is already submitted.'}, status=400)

        question = attempt.exam.questions.filter(pk=request.data.get('question')).first()
        if question is None:
            return Response({'error': 'That question is not part of this exam.'}, status=400)

        choice = None
        if request.data.get('choice') is not None:       # null clears the answer
            choice = question.choices.filter(pk=request.data['choice']).first()
            if choice is None:
                return Response({'error': 'That choice does not belong to the question.'}, status=400)

        Answer.objects.update_or_create(
            attempt=attempt, question=question, defaults={'selected_choice': choice})
        remaining = max(0, int((attempt.deadline - timezone.now()).total_seconds()))
        return Response({'saved': True, 'seconds_remaining': remaining})

    @action(detail=True, methods=['post'])
    def submit(self, request, pk=None):
        attempt = self.get_object()
        attempt.finalize_if_expired()
        if attempt.is_submitted:
            return Response({'error': 'This attempt is already submitted.'}, status=400)
        attempt.submit()
        return Response({
            'status': 'submitted',
            'score': attempt.score,
            'total_marks': attempt.exam.total_marks,
            'percentage': round(attempt.percentage, 2),
            'passed': attempt.passed,
        })
    
    @action(detail=True, methods=['get'])
    def result(self, request, pk=None):
        attempt = self.get_object()
        attempt.finalize_if_expired()
        if not attempt.is_submitted:
            return Response({'error': 'Submit the exam to see your result.'}, status=400)
        return Response(build_result(attempt))

    @action(detail=True, methods=['get'], url_path='result-pdf')
    def result_pdf(self, request, pk=None):
        attempt = self.get_object()
        attempt.finalize_if_expired()
        if not attempt.is_submitted:
            return Response({'error': 'Submit the exam to download your result.'}, status=400)
        r = build_result(attempt)

        response = HttpResponse(content_type='application/pdf')
        response['Content-Disposition'] = f'attachment; filename="result_exam{attempt.exam_id}.pdf"'
        pdf = canvas.Canvas(response, pagesize=A4)
        width, height = A4
        y = height - 60

        def write(text, size=11, gap=16, font='Helvetica'):
            nonlocal y
            if y < 60:
                pdf.showPage()
                y = height - 60
            pdf.setFont(font, size)
            pdf.drawString(50, y, text)
            y -= gap

        submitted = timezone.localtime(attempt.submitted_at)
        write('Exam Result', size=18, gap=30, font='Helvetica-Bold')
        write(f"Student: {request.user.username}")
        write(f"Exam: {r['exam']}")
        write(f"Submitted: {submitted:%d %b %Y, %I:%M %p}")
        write(f"Score: {r['score']} / {r['total_marks']}  ({r['percentage']}%)")
        write(f"Result: {'PASS' if r['passed'] else 'FAIL'}     Rank: {r['rank']}")
        write(f"Correct: {r['correct']}   Wrong: {r['wrong']}   Unanswered: {r['unanswered']}", gap=28)
        write('Answer Review', size=14, gap=22, font='Helvetica-Bold')

        for i, item in enumerate(r['review'], start=1):
            for n, chunk in enumerate(textwrap.wrap(item['text'], 90) or ['']):
                write(f"Q{i}. {chunk}" if n == 0 else f"      {chunk}", font='Helvetica-Bold')
            write(f"   Your answer: {item['your_answer'] or 'Not answered'}")
            write(f"   Correct answer: {item['correct_answer']}")
            write(f"   Status: {item['status'].capitalize()}", gap=24)

        pdf.save()
        return response

class NotificationViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = NotificationSerializer       # any logged-in user, sees only their own

    def get_queryset(self):
        qs = Notification.objects.filter(user=self.request.user)
        if self.request.query_params.get('unread') == 'true':
            qs = qs.filter(is_read=False)
        return qs

    @action(detail=True, methods=['post'], url_path='read')
    def mark_read(self, request, pk=None):
        n = self.get_object()
        n.is_read = True
        n.save()
        return Response({'status': 'read'})

    @action(detail=False, methods=['post'], url_path='read-all')
    def mark_all_read(self, request):
        updated = self.get_queryset().update(is_read=True)
        return Response({'marked_read': updated})

    @action(detail=False, methods=['get'], url_path='unread-count')
    def unread_count(self, request):
        return Response({'unread': self.get_queryset().filter(is_read=False).count()})

class PlatformStatsView(APIView):
    permission_classes = [IsAdmin]

    def get(self, request):
        User = get_user_model()

        users = {
            'total': User.objects.count(),
            'admins': User.objects.filter(role='admin').count(),
            'teachers': User.objects.filter(role='teacher').count(),
            'students': User.objects.filter(role='student').count(),
            'pending_approval': User.objects.filter(is_approved=False).count(),
        }

        content = {
            'subjects': Subject.objects.count(),
            'batches': Batch.objects.count(),
            'questions': Question.objects.count(),
            'ai_generated_questions': Question.objects.filter(is_ai_generated=True).count(),
            'unapproved_questions': Question.objects.filter(is_approved=False).count(),
            'exams': Exam.objects.count(),
            'published_exams': Exam.objects.filter(is_published=True).count(),
        }

        attempts = list(
            Attempt.objects.filter(submitted_at__isnull=False)
            .select_related('exam__subject')
        )
        n = len(attempts)

        by_subject = {}
        for a in attempts:
            d = by_subject.setdefault(a.exam.subject.name, {'attempts': 0, 'total': 0})
            d['attempts'] += 1
            d['total'] += a.percentage

        subjects = sorted(
            [{'subject': name,
              'attempts': d['attempts'],
              'average_percentage': round(d['total'] / d['attempts'], 1)}
             for name, d in by_subject.items()],
            key=lambda x: x['attempts'], reverse=True,
        )

        activity = {
            'total_attempts_started': Attempt.objects.count(),
            'submitted_attempts': n,
            'average_percentage': round(sum(a.percentage for a in attempts) / n, 1) if n else 0,
            'pass_rate': round(sum(1 for a in attempts if a.passed) / n * 100, 1) if n else 0,
        }

        return Response({
            'users': users,
            'content': content,
            'activity': activity,
            'subjects': subjects,
        })