from django.db.models import Avg
from django.shortcuts import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsAdminOrTeacher, IsStudent
from .ai import generate_study_tips, AIGenerationError
from .models import Attempt, Answer, Exam

WEAK_THRESHOLD = 60      # a topic under 60% accuracy counts as weak


def student_topic_stats(student):
    attempts = Attempt.objects.filter(student=student, submitted_at__isnull=False).select_related('exam')
    stats = {}
    for attempt in attempts:
        chosen = {a.question_id: a.selected_choice
                  for a in attempt.answers.select_related('selected_choice')}
        for q in attempt.exam.questions.select_related('subject'):
            key = (q.subject.name, q.topic)
            row = stats.setdefault(key, {'subject': q.subject.name, 'topic': q.topic,
                                         'total': 0, 'correct': 0})
            row['total'] += 1
            choice = chosen.get(q.id)
            if choice is not None and choice.is_correct:
                row['correct'] += 1

    result = []
    for row in stats.values():
        row['accuracy'] = round(row['correct'] / row['total'] * 100, 1)
        result.append(row)
    return sorted(result, key=lambda r: r['accuracy'])      # weakest first


def basic_tips(weak):
    return {
        'summary': 'These topics need more practice. Revise them and attempt more questions.',
        'tips': [f"Revise {w['topic']} ({w['subject']}): you got {w['accuracy']}% right."
                 for w in weak[:5]],
        'practice_topics': [w['topic'] for w in weak[:5]],
        'source': 'rule-based',
    }


class MyAnalyticsView(APIView):
    permission_classes = [IsStudent]

    def get(self, request):
        attempts = Attempt.objects.filter(student=request.user, submitted_at__isnull=False)
        avg = attempts.aggregate(avg=Avg('percentage'))['avg'] or 0
        topics = student_topic_stats(request.user)
        return Response({
            'exams_taken': attempts.count(),
            'average_percentage': round(avg, 2),
            'weak_threshold': WEAK_THRESHOLD,
            'weak_topics': [t for t in topics if t['accuracy'] < WEAK_THRESHOLD],
            'topics': topics,
        })


class MyTipsView(APIView):
    permission_classes = [IsStudent]

    def get(self, request):
        weak = [t for t in student_topic_stats(request.user) if t['accuracy'] < WEAK_THRESHOLD]
        if not weak:
            return Response({'summary': 'No weak topics found. Keep practising!',
                             'tips': [], 'practice_topics': [], 'source': 'none'})
        try:
            tips = generate_study_tips(weak)
            tips['source'] = 'ai'
        except AIGenerationError:
            tips = basic_tips(weak)             # still useful if the AI is unavailable
        return Response(tips)


class ExamAnalyticsView(APIView):
    permission_classes = [IsAdminOrTeacher]

    def get(self, request, exam_id):
        exams = Exam.objects.all() if request.user.role == 'admin' \
            else Exam.objects.filter(created_by=request.user)
        exam = get_object_or_404(exams, pk=exam_id)

        attempts = list(exam.attempts.filter(submitted_at__isnull=False))
        if not attempts:
            return Response({'exam': exam.title, 'attempts': 0,
                             'message': 'No submitted attempts yet.'})

        n = len(attempts)
        scores = [a.score for a in attempts]

        distribution = {'0-20': 0, '21-40': 0, '41-60': 0, '61-80': 0, '81-100': 0}
        for a in attempts:
            p = a.percentage
            key = ('0-20' if p <= 20 else '21-40' if p <= 40 else
                   '41-60' if p <= 60 else '61-80' if p <= 80 else '81-100')
            distribution[key] += 1

        correct_by_question = {}
        for ans in Answer.objects.filter(attempt__in=attempts).select_related('selected_choice'):
            if ans.selected_choice and ans.selected_choice.is_correct:
                correct_by_question[ans.question_id] = correct_by_question.get(ans.question_id, 0) + 1

        questions = [{
            'question_id': q.id,
            'text': q.text[:100],
            'topic': q.topic,
            'correct_rate': round(correct_by_question.get(q.id, 0) / n * 100, 1),
        } for q in exam.questions.all()]
        toughest = sorted(questions, key=lambda q: q['correct_rate'])[:5]

        return Response({
            'exam': exam.title,
            'attempts': n,
            'total_marks': exam.total_marks,
            'average_score': round(sum(scores) / n, 2),
            'average_percentage': round(sum(a.percentage for a in attempts) / n, 2),
            'highest_score': max(scores),
            'lowest_score': min(scores),
            'pass_rate': round(sum(1 for a in attempts if a.passed) / n * 100, 1),
            'score_distribution': distribution,
            'toughest_questions': toughest,
        })