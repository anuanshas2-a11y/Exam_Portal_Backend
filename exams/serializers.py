from rest_framework import serializers
from django.contrib.auth import get_user_model

from .models import Subject, Question, Choice, Batch, Exam, Notification

User = get_user_model()



class SubjectSerializer(serializers.ModelSerializer):
    class Meta:
        model = Subject
        fields = ['id', 'name', 'description']


class ChoiceSerializer(serializers.ModelSerializer):
    class Meta:
        model = Choice
        fields = ['id', 'text', 'is_correct']


class QuestionSerializer(serializers.ModelSerializer):
    choices = ChoiceSerializer(many=True)

    class Meta:
        model = Question
        fields = ['id', 'subject', 'topic', 'text', 'difficulty',
                  'is_ai_generated', 'is_approved', 'choices']
        read_only_fields = ['is_ai_generated']

    def validate_choices(self, value):
        if len(value) < 2:
            raise serializers.ValidationError('Add at least 2 choices.')
        if sum(1 for c in value if c['is_correct']) != 1:
            raise serializers.ValidationError('Exactly one choice must be correct.')
        return value

    def create(self, validated_data):
        choices = validated_data.pop('choices')
        question = Question.objects.create(**validated_data)
        Choice.objects.bulk_create([Choice(question=question, **c) for c in choices])
        return question

    def update(self, instance, validated_data):
        choices = validated_data.pop('choices', None)
        for key, val in validated_data.items():
            setattr(instance, key, val)
        instance.save()
        if choices is not None:
            instance.choices.all().delete()
            Choice.objects.bulk_create([Choice(question=instance, **c) for c in choices])
        return instance

class BatchSerializer(serializers.ModelSerializer):
    students = serializers.PrimaryKeyRelatedField(
        many=True, required=False, queryset=User.objects.filter(role='student'))

    class Meta:
        model = Batch
        fields = ['id', 'name', 'students']


class ExamSerializer(serializers.ModelSerializer):
    total_marks = serializers.IntegerField(read_only=True)
    question_count = serializers.IntegerField(source='questions.count', read_only=True)

    class Meta:
        model = Exam
        fields = ['id', 'title', 'subject', 'duration_minutes', 'marks_per_question',
                  'negative_marks', 'pass_percentage', 'start_time', 'end_time',
                  'is_published', 'batches', 'questions', 'question_count', 'total_marks']
        read_only_fields = ['is_published']      # only changed through publish/unpublish

    def validate(self, attrs):
        start = attrs.get('start_time', getattr(self.instance, 'start_time', None))
        end = attrs.get('end_time', getattr(self.instance, 'end_time', None))
        if start and end and end <= start:
            raise serializers.ValidationError('end_time must be after start_time.')

        subject = attrs.get('subject', getattr(self.instance, 'subject', None))
        user = self.context['request'].user
        for q in attrs.get('questions', []):
            if q.subject_id != subject.id:
                raise serializers.ValidationError(f'Question {q.id} is not in subject "{subject.name}".')
            if not q.is_approved:
                raise serializers.ValidationError(f'Question {q.id} is not approved yet.')
            if user.role == 'teacher' and q.created_by_id != user.id:
                raise serializers.ValidationError(f'Question {q.id} is not yours.')
        return attrs


class StudentExamSerializer(serializers.ModelSerializer):
    """What a student sees: no question list, no answers."""
    total_marks = serializers.IntegerField(read_only=True)
    question_count = serializers.IntegerField(source='questions.count', read_only=True)
    subject_name = serializers.CharField(source='subject.name', read_only=True)

    class Meta:
        model = Exam
        fields = ['id', 'title', 'subject_name', 'duration_minutes', 'total_marks',
        'question_count', 'pass_percentage', 'start_time', 'end_time']

class GenerateQuestionsSerializer(serializers.Serializer):
    subject = serializers.PrimaryKeyRelatedField(queryset=Subject.objects.all())
    topic = serializers.CharField(max_length=100)
    source_text = serializers.CharField(required=False, allow_blank=True, max_length=8000)
    count = serializers.IntegerField(min_value=1, max_value=10, default=5)
    difficulty = serializers.ChoiceField(choices=Question.Difficulty.choices, default='easy')

class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ['id', 'kind', 'message', 'exam', 'is_read', 'created_at']
        read_only_fields = fields