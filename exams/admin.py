from django.contrib import admin
from django.contrib import admin
from .models import Subject, Question, Choice,Batch,Exam,Attempt, Answer, Notification

admin.site.register(Subject)
admin.site.register(Question)
admin.site.register(Choice)
admin.site.register(Batch)
admin.site.register(Exam)
admin.site.register(Attempt)
admin.site.register(Answer)
admin.site.register(Notification)