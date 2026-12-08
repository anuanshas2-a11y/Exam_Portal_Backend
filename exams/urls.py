from django.urls import path
from rest_framework.routers import DefaultRouter

from .views import SubjectViewSet, QuestionViewSet, BatchViewSet, ExamViewSet, AttemptViewSet, NotificationViewSet,PlatformStatsView
from .analytics import MyAnalyticsView, MyTipsView, ExamAnalyticsView

router = DefaultRouter()
router.register('subjects', SubjectViewSet, basename='subject')
router.register('questions', QuestionViewSet, basename='question')
router.register('batches', BatchViewSet, basename='batch')
router.register('exams', ExamViewSet, basename='exam')
router.register('attempts', AttemptViewSet, basename='attempt')
router.register('notifications', NotificationViewSet, basename='notification')

urlpatterns = router.urls + [
    path('analytics/me/', MyAnalyticsView.as_view()),
    path('analytics/me/tips/', MyTipsView.as_view()),
    path('analytics/exams/<int:exam_id>/', ExamAnalyticsView.as_view()),
    path('analytics/platform/', PlatformStatsView.as_view()),
]